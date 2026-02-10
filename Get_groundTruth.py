import json
import time
import pandas as pd
from tqdm import tqdm
import os
import glob
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed, wait, FIRST_COMPLETED
import sqlite3
from pathlib import Path
import numpy as np
import re
from functools import lru_cache
import time
from datetime import datetime
from Extract_Entities import text_extrac_process
from dotenv import load_dotenv
import requests
from queue import Queue
import warnings
warnings.filterwarnings("ignore")
load_dotenv()
LLM_API_URL = os.getenv('LLM_API_URL')
LLM_MODEL_NAME = os.getenv('LLM_MODEL_NAME')
LLM_API_URL2 = os.getenv('LLM_API_URL2')
LLM_MODEL_NAME2 = os.getenv('LLM_MODEL_NAME2')

API_KEY = os.getenv('API_KEY')
ALL_TOKENS=0
_TOKENS_LOCK = threading.Lock()
LLM_CALL_INTERVAL = float(os.getenv('LLM_CALL_INTERVAL', '0.32'))
# lock + last call timestamp to enforce minimum interval between API calls across threads
_LLM_RATE_LOCKS = [threading.Lock(), threading.Lock()]
_LLM_LAST_CALLS = [0.0, 0.0]

def get_now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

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

@lru_cache(maxsize=500000)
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
- 请综合放射诊断和临床诊断，通过两者的交集总结出标准化的医学诊断结论，不得输出与放射诊断涉及部位无关的诊断内容
- 你的输出要求简洁明了，避免冗长描述，符合标准化的医学诊断格式
## 示例
- 放射诊断:"双侧额顶叶，基底节区多发腔梗，缺血灶"
- 临床诊断:"入院时间: 2024-07-31 00:00:00, 出院诊断: 脑动脉未特指的闭塞或狭窄引起的脑梗死;脑缺血灶;顶叶出血;大脑中动脉闭塞;脑动脉粥样硬化;颈内动脉斑块;坠积性肺炎;脑白质病;颅内脂肪瘤;额骨良性肿瘤;睡眠障碍;器质性精神障碍;肺肿物;脊柱侧弯;冠状动脉粥样硬化性心脏病;冠状动脉支架植入后状态;腰椎术后; "
- 输出:"脑动脉闭塞引起的额顶叶，基底节区多发脑梗死及缺血灶"
## 输入:
- 放射诊断:"{radiology_diagnosis}"
- 临床诊断:"{clinical_diagnosis}"
## 输出格式：
- 直接输出你的诊断结论文本，不需要任何多余的说明
"""
    return prompt

@lru_cache(maxsize=50000)
def call_llm_api(prompt:str, model_name:str, api_url:str, server_id:int):
    """
    调用本地部署的LLM API。
    参数:
        prompt (str): 发送给模型的提示词。
        model_name (str): 要使用的模型名称。
        api_url (str): API的URL。
        server_id (int): 服务器索引 (0 或 1)。
    返回:
        str: 模型返回的文本内容。
    """
    global ALL_TOKENS
    headers = {"Content-Type": "application/json",
                "Authorization":API_KEY}
    payload = {
        "model": model_name,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1, # 对于抽取和命名任务，使用低temperature以保证稳定性
        "max_tokens":1024,
        "stream": False
    }
    global _LLM_LAST_CALLS
    try:
        # rate limiting: ensure at least LLM_CALL_INTERVAL seconds between API calls
        if LLM_CALL_INTERVAL and LLM_CALL_INTERVAL > 0:
            with _LLM_RATE_LOCKS[server_id]:
                now = time.time()
                wait = LLM_CALL_INTERVAL - (now - _LLM_LAST_CALLS[server_id])
                if wait > 0:
                    time.sleep(wait)
                # update last call time
                _LLM_LAST_CALLS[server_id] = time.time()
        session = requests.Session()
        session.verify = False
        # response = requests.post(LLM_API_URL, headers=headers, data=json.dumps(payload), timeout=240)
        response = session.post(url=api_url, headers=headers, json=payload, timeout=240)
        response.raise_for_status()
        parseStr= response.json()["choices"][0]["message"]["content"]
        with _TOKENS_LOCK:
            ALL_TOKENS += response.json().get('usage', {}).get('total_tokens', 0)
        parseStr=re.sub(r'<think>.*?</think>', '', parseStr.replace("\n"," "),flags=re.DOTALL | re.MULTILINE |re.I)
        return parseStr
    except requests.exceptions.RequestException as e:
        print(f"调用LLM API时发生网络错误: {e}")
        return None


def merge_excel_files(corpus_dir='radiology_data'):
    # 获取所有Excel文件路径
    excel_files = glob.glob(os.path.join(corpus_dir, "all_data_match*.xlsx"))
    print(f"[{get_now()}] Found {len(excel_files)} Excel files to merge.")
    # 读取并合并所有Excel文件
    dataframes = []
    for file in excel_files:
        try:
            df = pd.read_excel(file)
            dataframes.append(df)
            print(f"[{get_now()}] Read {file} with {len(df)} records")
        except Exception as e:
            print(f"[{get_now()}] Error reading file {file}: {e}")
    
    # 合并所有数据
    if not dataframes:
        raise ValueError("未找到任何有效的Excel文件")
    
    combined_df = pd.concat(dataframes, ignore_index=True)
    # combined_df = combined_df.drop_duplicates("结论").reset_index(drop=True)
    # combined_df=combined_df[:1000]
    print(f"[{get_now()}] Finished merging {len(excel_files)} files; total {len(combined_df)} reports")
    return combined_df


def db_writer_worker(db_path, update_queue):
    """
    专门负责数据库写入的线程。
    """
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    
    gt_batch = []
    processed_batch = []
    commit_counter = 0
    
    try:
        while True:
            item = update_queue.get()
            if item is None:
                if gt_batch:
                    cur.executemany('UPDATE reports SET groundTruth=?, processed=1 WHERE unique_id=?', gt_batch)
                if processed_batch:
                    cur.executemany('UPDATE reports SET processed=1 WHERE unique_id=?', processed_batch)
                conn.commit()
                tqdm.write(f"[{get_now()}] [DB] Final commit completed.")
                update_queue.task_done()
                break
            
            idx, updates, checked_uids = item
            
            # 分离出有结果的更新和单纯的已处理状态更新
            update_uids = {up['unique_id'] for up in updates}
            preview_data = []
            for up in updates:
                gt_batch.append((up['groundTruth'], up['unique_id']))
                preview_data.append(up)
            
            if preview_data:
                with open('result/preview.jsonl', 'w', encoding='utf-8') as f:
                    for entry in preview_data:
                        f.write(json.dumps(entry, ensure_ascii=False) + '\n')
            
            for uid in checked_uids:
                if uid not in update_uids:
                    processed_batch.append((uid,))
            
            commit_counter += 1
            if len(gt_batch) >= 200 or len(processed_batch) >= 500:
                if gt_batch:
                    cur.executemany('UPDATE reports SET groundTruth=?, processed=1 WHERE unique_id=?', gt_batch)
                    gt_batch = []
                if processed_batch:
                    cur.executemany('UPDATE reports SET processed=1 WHERE unique_id=?', processed_batch)
                    processed_batch = []
                conn.commit()
            
            update_queue.task_done()
    except Exception as e:
        tqdm.write(f"[{get_now()}] [DB Error] {e}")
    finally:
        conn.close()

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

def validate_llm_server(api_url: str, model_name: str) -> bool:
    """
    验证 LLM 服务器是否可用。
    """
    if not api_url or not model_name:
        return False
    
    headers = {
        "Content-Type": "application/json",
        "Authorization": API_KEY
    }
    payload = {
        "model": model_name,
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 1,
        "stream": False
    }
    try:
        session = requests.Session()
        session.verify = False
        response = session.post(url=api_url, headers=headers, json=payload, timeout=30)
        return response.status_code == 200
    except Exception as e:
        print(f"[{get_now()}] 验证服务器 {api_url} 失败: {e}")
        return False

def main():
    db_path = 'result/reports.db'
    corpus_dir = 'radiology_data'
    threads = int(os.getenv('LLM_THREADS', '10'))
    print(f"[{get_now()}] Using {threads} threads for LLM calls.")

    # Validate servers
    available_servers = []
    if validate_llm_server(LLM_API_URL, LLM_MODEL_NAME):
        available_servers.append(0)
        print(f"[{get_now()}] Server 1 ({LLM_API_URL}) is available.")
    else:
        print(f"[{get_now()}] Server 1 ({LLM_API_URL}) is unavailable and will be disabled.")

    if LLM_API_URL2 and LLM_MODEL_NAME2:
        if validate_llm_server(LLM_API_URL2, LLM_MODEL_NAME2):
            available_servers.append(1)
            print(f"[{get_now()}] Server 2 ({LLM_API_URL2}) is available.")
        else:
            print(f"[{get_now()}] Server 2 ({LLM_API_URL2}) is unavailable and will be disabled.")

    if not available_servers:
        print(f"[{get_now()}] Error: No available LLM servers. Exiting.")
        return

    # Ensure groundTruth and processed columns exist in reports table
    try:
        with sqlite3.connect(db_path) as conn:
            # Check existing columns
            cur = conn.cursor()
            cur.execute("PRAGMA table_info(reports)")
            columns = [col[1] for col in cur.fetchall()]
            
            gt_existed = 'groundTruth' in columns
            proc_existed = 'processed' in columns

            if not gt_existed:
                conn.execute("ALTER TABLE reports ADD COLUMN groundTruth TEXT")
                print(f"[{get_now()}] Added column 'groundTruth'.")
            
            if not proc_existed:
                conn.execute("ALTER TABLE reports ADD COLUMN processed INTEGER DEFAULT 0")
                print(f"[{get_now()}] Added column 'processed'.")
                # 兼容性迁移：如果之前已经有 groundTruth 数据，将其 processed 置为 1
                if gt_existed:
                    cur.execute("UPDATE reports SET processed = 1 WHERE groundTruth IS NOT NULL AND groundTruth != ''")
                    print(f"[{get_now()}] Migrated {cur.rowcount} existing results to 'processed' status.")
            
            # Create index for resumption speed
            conn.execute("CREATE INDEX IF NOT EXISTS idx_processed_yxh ON reports(processed, 影像号)")
            conn.commit()
            print(f"[{get_now()}] Database table check completed.")
    except Exception as e:
        print(f"[{get_now()}] Database setup error: {e}")

    # Initialize server queue for load balancing
    server_queue = Queue()
    for i in range(threads):
        # Cycle through available servers
        server_id = available_servers[i % len(available_servers)]
        server_queue.put(server_id)

    excel_df = merge_excel_files(corpus_dir=corpus_dir)
    
    # Use database to resume
    with sqlite3.connect(db_path) as conn:
        # Get processed 影像号. A 影像号 is considered processed if all its "Conclusion" reports are marked as processed=1
        # To simplify and ensure correctness, we'll just check for any record with processed=1 for that 影像号
        # because our logic processes all records for a 影像号 at once.
        print(f"[{get_now()}] Fetching processed records from database to resume...")
        processed_yxhs = set(pd.read_sql('SELECT DISTINCT 影像号 FROM reports WHERE processed=1', conn)['影像号'])
    
    print(f"[{get_now()}] Loaded {len(processed_yxhs)} processed reports (by 影像号) from database.")

    _start_time = time.time()
    
    db_update_queue = Queue()
    db_writer_thread = threading.Thread(
        target=db_writer_worker,
        args=(db_path, db_update_queue),
        daemon=True
    )
    db_writer_thread.start()

    def process_row_task(row_data, reports_data):
        index, yxh, pathology, discharge_diag = row_data
        checked_uids = [r[0] for r in reports_data] # text_index is at r[0]
        try:
            if pd.isna(pathology) and pd.isna(discharge_diag):
                return index, [], checked_uids
            if not reports_data:
                return index, [], checked_uids
            
            clinical_parts = []
            if not pd.isna(discharge_diag):
                clinical_parts.append(str(discharge_diag))
            if not pd.isna(pathology):
                clinical_parts.append(str(pathology))
            clinical_diagnosis = '; '.join(clinical_parts)

            updates = []
            for record in reports_data:
                uid, partlist, orientation, radiology_diagnosis = record
                if not matche_radiology_clinical(partlist, orientation, clinical_diagnosis):
                    continue
                prompt = build_groundTruth_prompt(radiology_diagnosis, clinical_diagnosis)
                
                server_id = server_queue.get()
                try:
                    curr_url, curr_model = (LLM_API_URL, LLM_MODEL_NAME) if server_id == 0 else (LLM_API_URL2, LLM_MODEL_NAME2)
                    response_text = call_llm_api(prompt, curr_model, curr_url, server_id)
                finally:
                    server_queue.put(server_id)

                if response_text and "无法" not in response_text:
                    updates.append({
                        "影像号": yxh,
                        "unique_id": uid,
                        "放射诊断": radiology_diagnosis,
                        "临床诊断": clinical_diagnosis,
                        "groundTruth": response_text,
                        "time": get_now()
                    })
            return index, updates, checked_uids
        except Exception as e:
            tqdm.write(f"[{get_now()}] Error processing index {index}: {e}")
            return index, [], checked_uids

    CHUNK_SIZE = 5000 
    all_rows = [row for row in excel_df.itertuples() if getattr(row, '影像号') not in processed_yxhs]
    total_to_process = len(all_rows)
    
    if total_to_process == 0:
        print(f"[{get_now()}] No remaining tasks to process.")
    else:
        pbar = tqdm(total=total_to_process, desc="Processing reports")
        with ThreadPoolExecutor(max_workers=threads) as executor:
            active_futures = set()
            row_idx = 0
            
            while row_idx < total_to_process or active_futures:
                # Fill the queue
                while row_idx < total_to_process and len(active_futures) < threads * 3:
                    current_chunk_start = row_idx
                    current_chunk_end = min(row_idx + CHUNK_SIZE, total_to_process)
                    chunk = all_rows[current_chunk_start : current_chunk_end]
                    
                    tqdm.write(f"[{get_now()}] [Main] Fetching DB data for chunk {current_chunk_start}-{current_chunk_end}...")
                    chunk_yxhs = list(set(getattr(row, '影像号') for row in chunk))
                    placeholders = ','.join(['?'] * len(chunk_yxhs))
                    with sqlite3.connect(db_path) as conn:
                        cur = conn.cursor()
                        cur.execute(
                            f'select 影像号, unique_id, partlist, orientation, original_short_sentence from reports where 影像号 in ({placeholders}) and report_field="Conclusion"',
                            chunk_yxhs
                        )
                        reports_lookup = {}
                        for r in cur.fetchall():
                            yxh = r[0]
                            if yxh not in reports_lookup: reports_lookup[yxh] = []
                            reports_lookup[yxh].append(r[1:])
                    
                    # Submit tasks
                    for row in chunk:
                        row_data = (row.Index, getattr(row, '影像号'), getattr(row, '病理', np.nan), getattr(row, '出院诊断', np.nan))
                        future = executor.submit(process_row_task, row_data, reports_lookup.get(row_data[1], []))
                        active_futures.add(future)
                    
                    row_idx = current_chunk_end

                # Wait for any to complete
                if active_futures:
                    done, active_futures = wait(active_futures, return_when=FIRST_COMPLETED)
                    for future in done:
                        try:
                            idx, updates, checked_uids = future.result()
                            db_update_queue.put((idx, updates, checked_uids))
                        except Exception as e:
                            tqdm.write(f"[{get_now()}] Future error: {e}")
                        
                        pbar.update(1)
                        processed_count_current = pbar.n
                        
                        if processed_count_current % 1000 == 0:
                            elapsed = time.time() - _start_time
                            rate = processed_count_current / elapsed if elapsed > 0 else 0
                            eta_str = "Unknown"
                            if rate > 0:
                                seconds_left = (total_to_process - processed_count_current) / rate
                                m, s = divmod(int(seconds_left), 60)
                                h, m = divmod(m, 60)
                                eta_str = f"{h:02d}:{m:02d}:{s:02d}"
                            
                            tokens_k = ALL_TOKENS / 1000 if ALL_TOKENS else 0.0
                            tqdm.write(f"[{get_now()}] Tokens ~ {tokens_k:.2f}K, ETA: {eta_str}")
            pbar.close()

    # Finish signals
    db_update_queue.put(None)
    db_writer_thread.join()
    print(f"[{get_now()}] Processing completed. Database updated.")
if __name__ == '__main__':
    main()
