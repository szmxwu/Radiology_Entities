from Gener_standardPart import get_standardPart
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


def process_file(filename:str):
    # 合并Excel文件
    combined_df = pd.read_excel(filename)
    # 处理每条记录，获取标准化部位信息
    print(f"Processing {len(combined_df)} reports for standardization")
    combined_df['标准化部位'] = pd.Series([None] * len(combined_df), dtype="object")
    combined_df['部位数量'] = pd.Series([pd.NA] * len(combined_df), dtype="Int64")
    combined_df['部位详情'] = pd.Series([None] * len(combined_df), dtype="object")
    for index, row in tqdm(combined_df.iterrows(), total=len(combined_df), desc="Processing reports"):
        if pd.isna(row['部位']) or pd.isna(row['结论']):
            continue
        standard_part_info = get_standardPart(row['部位'], row['设备'])
        if standard_part_info['StandardPart'] == '':
            standard_part_info = get_standardPart(row['结论'], row['设备'])
        combined_df.at[index, '标准化部位'] = standard_part_info['StandardPart']
        # if standard_part_info['StandardPart']=="上肢":
        #     print(row['部位'])
        combined_df.at[index, '部位数量'] = standard_part_info['parts_sum']
        part_list = standard_part_info.get('Part_list')
        if isinstance(part_list, (list, dict)):
            part_list = json.dumps(part_list, ensure_ascii=False)
        combined_df.at[index, '部位详情'] = part_list
    
    combined_df.to_excel(filename, index=False)
    print(f"Standardized parts information saved to {filename}")
    
if __name__ == "__main__":
    # 在主进程中发现要处理的 Excel 文件，然后为每个文件启动一个子进程处理
    multiprocessing.freeze_support()
    corpus_dir = 'radiology_data'
    excel_files = glob.glob(os.path.join(corpus_dir, "all_data_match*.xlsx"))

    if not excel_files:
        print(f"No excel files found in {corpus_dir}")
        exit(0)

    max_workers = min(len(excel_files), multiprocessing.cpu_count() or 1)
    print(f"Found {len(excel_files)} files. Using up to {max_workers} worker processes.")

    # 启动进程池（自管理），每个进程处理一个文件，最多并发 max_workers 个
    active = []  # list of tuples (Process, filename)

    for f in excel_files:
        p = multiprocessing.Process(target=process_file, args=(f,))
        p.start()
        print(f"Started process {p.pid} for {f}")
        active.append((p, f))

        # 如果达到并发上限，等待至少一个子进程结束再继续启动
        while len(active) >= max_workers:
            for proc, fname in list(active):
                if not proc.is_alive():
                    proc.join()
                    print(f"Process {proc.pid} finished for {fname} (exitcode={proc.exitcode})")
                    active.remove((proc, fname))
                    break
            else:
                time.sleep(0.5)

    # 等待所有剩余子进程完成
    for proc, fname in active:
        proc.join()
        print(f"Process {proc.pid} finished for {fname} (exitcode={proc.exitcode})")

