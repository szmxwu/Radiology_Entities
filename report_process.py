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
# 进程间共享的进度计数器引用（由 init_worker 在 worker 中设置）
PROGRESS = None
PROGRESS_LOCK = None

def init_worker(progress, lock):
    """Initializer for worker processes. Must be module-level so it can be pickled by 'spawn'."""
    global PROGRESS, PROGRESS_LOCK
    PROGRESS = progress
    PROGRESS_LOCK = lock
def merge_excel_files(corpus_dir='radiology_data'):
    # 获取所有Excel文件路径
    excel_files = glob.glob(os.path.join(corpus_dir, "*.xlsx"))
    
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
    combined_df = combined_df.drop_duplicates("结论").reset_index(drop=True)
    # combined_df=combined_df[:1000]
    print(f"Finished merging {len(excel_files)} files; total {len(combined_df)} reports")
    return combined_df


def process_chunks(report_chunks):
    """处理每块Dataframe记录的函数。
    Worker 将结果写入临时 jsonl 文件并返回该文件路径。
    同时在处理每一行后更新共享的 PROGRESS 计数器（由 initializer 设置）。
    """
    results_file = None
    try:
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.jsonl', prefix='proc_res_')
        results_file = tmp.name
        tmp.close()
        with open(results_file, 'a', encoding='utf-8') as fout:
            for index, row in report_chunks.iterrows():
                # 替换DX为DR
                modality = row.get('设备', '')
                if pd.notna(modality):
                    modality = modality.replace("DX", "DR")
                else:
                    # 无效行仍计数，以便主进程进度准确
                    try:
                        if PROGRESS is not None:
                            with PROGRESS_LOCK:
                                PROGRESS.value += 1
                    except Exception:
                        try:
                            PROGRESS.value += 1
                        except Exception:
                            pass
                    continue

                # 跳过不符合条件的记录
                if modality not in ["CT", "MR", "DR", "MG", "DX"]:
                    try:
                        if PROGRESS is not None:
                            with PROGRESS_LOCK:
                                PROGRESS.value += 1
                    except Exception:
                        try:
                            PROGRESS.value += 1
                        except Exception:
                            pass
                    continue
                if not isinstance(row['描述'], str) or not isinstance(row['结论'], str) or not isinstance(row['部位'], str):
                    try:
                        if PROGRESS is not None:
                            with PROGRESS_LOCK:
                                PROGRESS.value += 1
                    except Exception:
                        try:
                            PROGRESS.value += 1
                        except Exception:
                            pass
                    continue

                # 检查是否符合忽略条件
                study_part = row.get('部位', '')
                if any(condition.get('modality') == modality and condition.get('部位') in str(study_part)
                       for condition in ignore_conditions):
                    try:
                        if PROGRESS is not None:
                            with PROGRESS_LOCK:
                                PROGRESS.value += 1
                    except Exception:
                        try:
                            PROGRESS.value += 1
                        except Exception:
                            pass
                    continue

                report = Report(
                    ReportStr=row['描述'],
                    ConclusionStr=row['结论'],
                    StudyPart=row['部位'],
                    Sex=str(row['性别']),
                    modality=modality,
                    applyTable=""
                )
                record = report_extrac_process(ReportTxt=report)
                single_result = []
                for idx, item in enumerate(record):
                    item['unique_id'] = row['unique_id']
                    item['text_index'] = idx
                    item['影像号'] = row['影像号']
                    item['modality'] = modality
                    wanted = ['unique_id', 'text_index', '影像号', 'modality', 'partlist', 'Field', 'original_short_sentence', 'positive', 'measure', 'percent', 'volume']
                    single_result.append({k: item[k] for k in wanted})
                if single_result:
                    for item in single_result:
                        fout.write(json.dumps(item, ensure_ascii=False) + "\n")

                # 每处理完一行（无论是否产生结果）都更新进度
                try:
                    if PROGRESS is not None:
                        with PROGRESS_LOCK:
                            PROGRESS.value += 1
                except Exception:
                    try:
                        PROGRESS.value += 1
                    except Exception:
                        pass

        return results_file
    except Exception as e:
        print(f"Error in process_chunks: {e}")
        import traceback
        traceback.print_exc()
        if results_file and os.path.exists(results_file):
            return results_file
        return None


def process_corpus_excel_files(combined_df, num_processes=6, output_path: Optional[str]=None):
    """
    处理语料库的Excel文件
    """
    
    combined_df['unique_id'] = range(len(combined_df))
    startTime=time.time()

    # 将数据按固定块大小切分，减少单次进程返回的大数据量
    chunk_size = 500
    report_chunks = [combined_df[i:i + chunk_size] for i in range(0, len(combined_df), chunk_size)]

    total_rows = len(combined_df)

    # 使用 spawn 上下文以避免 fork 时继承大量父进程内存；同时设置 maxtasksperchild
    ctx = multiprocessing.get_context('spawn')

    # 共享进度计数器和锁（必须使用同一上下文创建）
    progress_value = ctx.Value('i', 0)
    progress_lock = ctx.Lock()

    # 监控线程：在主进程中运行，用于将共享计数器映射到 tqdm
    def monitor_progress(progress, total):
        pbar = tqdm(total=total, desc='总进度', position=0)
        last = 0
        try:
            while True:
                # 使用 Value 的内部锁安全读取
                try:
                    with progress.get_lock():
                        current = progress.value
                except Exception:
                    current = progress.value
                delta = current - last
                if delta > 0:
                    pbar.update(delta)
                    last = current
                if current >= total:
                    break
                time.sleep(0.2)
        finally:
            # 确保进度条最终到位并关闭
            try:
                with progress.get_lock():
                    final = progress.value
            except Exception:
                final = progress.value
            if final > last:
                pbar.update(final - last)
            pbar.close()

    with ctx.Pool(processes=num_processes, initializer=init_worker, initargs=(progress_value, progress_lock), maxtasksperchild=50) as pool:
        monitor_thread = threading.Thread(target=monitor_progress, args=(progress_value, total_rows), daemon=True)
        monitor_thread.start()

        async_res = pool.map_async(process_chunks, report_chunks)
        temp_paths = async_res.get()  # 这是每个 worker 返回的临时文件路径列表

        # 确保进度计数达到总数
        try:
            with progress_value.get_lock():
                progress_value.value = total_rows
        except Exception:
            progress_value.value = total_rows

        monitor_thread.join()

    # 将 worker 产生的临时文件（每行是一个 JSON 对象）流式合并到输出文件，避免占用大量内存
    if output_path:
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        written = 0
        with open(output_path, 'w', encoding='utf-8') as out:
            for p in temp_paths:
                if not p:
                    continue
                try:
                    with open(p, 'r', encoding='utf-8') as fin:
                        for line in fin:
                            out.write(line)
                            written += 1
                except Exception:
                    continue
                finally:
                    try:
                        os.remove(p)
                    except Exception:
                        pass
        result = written
    else:
        # 兼容旧行为：把所有内容读入内存（仅在用户明确不提供 output_path 时启用）
        merged = []
        for p in temp_paths:
            if not p:
                continue
            try:
                with open(p, 'r', encoding='utf-8') as fin:
                    for line in fin:
                        try:
                            merged.append(json.loads(line))
                        except Exception:
                            continue
            except Exception:
                continue
            finally:
                try:
                    os.remove(p)
                except Exception:
                    pass
        result = merged
    # result=process_chunks(combined_df)
    # 兼容 result 为 int(写入行数) 或 list 的情况
    try:
        count = len(result) if not isinstance(result, int) else result
    except Exception:
        count = result if isinstance(result, int) else 0
    elapsed = time.time() - startTime
    avg_ms = (elapsed / len(combined_df) * 1000) if len(combined_df) > 0 else 0
    print(f"Processing completed: {count} rows obtained, elapsed {elapsed:.2f}s, avg {avg_ms:.4f} ms/report")
    return result

if __name__ == "__main__":
    print(datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Start processing corpus Excel files...")
    all_data = merge_excel_files()
    print(datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Start text extraction...")
    out_path = "result/reports.jsonl"
    process_corpus_excel_files(all_data, output_path=out_path)
    print("Results saved to:", out_path)