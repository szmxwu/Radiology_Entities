import json
import os
import glob
from pathlib import Path
import warnings

import pandas as pd
import ast
import json as _json
from tqdm import tqdm
import re
from collections import Counter
import random
MAX_SAMPLES_PER_PART = 800
warnings.filterwarnings("ignore")
# project repo root (two levels up from this file)
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_DIR = REPO_ROOT / 'output'

def merge_excel_files(corpus_dir: str = None) -> pd.DataFrame:
    """Read and merge Excel files named like all_data_match*.xlsx under corpus_dir.

    If `corpus_dir` is None, resolve it relative to the project root based on this
    script's location (two levels up -> project root, then `radiology_data`). This
    makes the function behave the same regardless of current working directory.

    Optimizations:
    - Only read needed columns to reduce memory and parsing time.
    - Force '影像号' to string and strip whitespace so lookups match JSON values.
    - Drop duplicate '影像号' keeping the first occurrence.
    """
    # resolve default corpus_dir relative to this script to avoid cwd-dependency
    if corpus_dir is None:
        repo_root = Path(__file__).resolve().parent.parent
        corpus_dir = str(repo_root / 'radiology_data')
    pattern = os.path.join(corpus_dir, "all_data_match*.xlsx")
    excel_files = glob.glob(pattern)

    if not excel_files:
        raise ValueError(f"未找到任何符合模式的Excel文件: {pattern}")

    # usecols = ['影像号', '部位', '标准化部位', '部位详情']
    dataframes = []
    for file in excel_files:
        try:
            df = pd.read_excel(file,  dtype={'影像号': str})
            dataframes.append(df)
            print(f"Read file {file} with {len(df)} records")
        except Exception as e:
            print(f"Error reading file {file}: {e}")

    if not dataframes:
        raise ValueError("未找到任何有效的Excel文件（或读取失败）")

    combined_df = pd.concat(dataframes, ignore_index=True)
    print(f"Finished merging {len(excel_files)} files; total {len(combined_df)} ")
    # 返回并保留影像号列（可选构建索引）
    return combined_df
    # 解析 `部位详情` 字段，新增列：Position_orientation, Exam_orientation, Exam_method, Exam_special
def parse_part_details_column(df, col='部位详情'):
    """Parse a column containing string representation of list-of-dicts into JSON-like python objects
    and create four new columns by joining values for keys across list elements.

    Adds:
    - col + '_json' : parsed Python list (or empty list)
    - 'Position_orientation', 'Exam_orientation', 'Exam_method', 'Exam_special'
    """
    def parse_cell(cell):
        if pd.isna(cell) or cell == '' or cell is None:
            return []
        # already parsed
        if isinstance(cell, (list, dict)):
            return cell
        s = str(cell).strip()
        # try ast.literal_eval first (handles Python single-quoted dicts/lists)
        try:
            val = ast.literal_eval(s)
            return val
        except Exception:
            pass
        # then try json.loads
        try:
            return _json.loads(s)
        except Exception:
            # fallback: replace single quotes with double quotes (best-effort)
            try:
                return _json.loads(s.replace("'", '"'))
            except Exception:
                return []

    parsed_all = []
    pos_list = []
    exam_ori_list = []
    exam_method_list = []
    exam_special_list = []

    for cell in df[col].fillna('').tolist():
        parsed = parse_cell(cell)
        # normalize to list
        if isinstance(parsed, dict):
            parsed = [parsed]
        if not isinstance(parsed, list):
            parsed = []

        parsed_all.append(parsed)

        # accumulate
        acc_pos = []
        acc_exam_ori = []
        acc_exam_method = []
        acc_exam_special = []

        for item in parsed:
            if not isinstance(item, dict):
                continue
            # Position_orientation
            v = item.get('Position_orientation', [])
            if isinstance(v, list):
                acc_pos.extend([str(x) for x in v if x is not None and x != ''])
            elif v is not None and v != '':
                acc_pos.append(str(v))

            # Exam_orientation
            v = item.get('Exam_orientation', [])
            if isinstance(v, list):
                acc_exam_ori.extend([str(x) for x in v if x is not None and x != ''])
            elif v is not None and v != '':
                acc_exam_ori.append(str(v))

            # Exam_method
            v = item.get('Exam_method', '')
            if isinstance(v, list):
                acc_exam_method.extend([str(x) for x in v if x is not None and x != ''])
            elif v is not None and v != '':
                acc_exam_method.append(str(v))

            # Exam_special
            v = item.get('Exam_special', [])
            if isinstance(v, list):
                acc_exam_special.extend(list(set([x for subitem in v for x in subitem])))
            elif v is not None and v != '':
                acc_exam_special.append(str(v))

        # helper to join unique while preserving order
        def join_unique(lst):
            seen = set()
            out = []
            for x in lst:
                if x not in seen:
                    seen.add(x)
                    out.append(x)
            return ",".join(out)

        pos_list.append(join_unique(acc_pos))
        exam_ori_list.append(join_unique(acc_exam_ori))
        exam_method_list.append(join_unique(acc_exam_method))
        exam_special_list.append(join_unique(acc_exam_special))

    df[col + '_json'] = parsed_all
    df['Position_orientation'] = pos_list
    df['Exam_orientation'] = exam_ori_list
    df['Exam_method'] = exam_method_list
    df['Exam_special'] = exam_special_list
    return df
# ---------- Markdown 报表函数 ----------
def print_markdown_report(df, out_path: str = None):
    """Print overall standardized-part counts and per-part detailed distributions in Markdown.

    If out_path is provided (or default output/report.md), also save the markdown to that file.
    Returns the markdown string.
    """
    def split_parts(cell):
        if pd.isna(cell) or cell == '':
            return []
        return [p.strip() for p in str(cell).split(',') if p.strip()]

    lines = []

    # overall counts
    all_parts_series = df['标准化部位'].fillna('').apply(split_parts)
    overall_counter = Counter()
    for parts in all_parts_series:
        overall_counter.update(parts)

    lines.append("## 标准化部位统计总表")
    lines.append("| 部位 | 计数 |")
    lines.append("|---|---:|")
    for part, cnt in overall_counter.most_common():
        lines.append(f"| {part} | {cnt} |")

    # per-part detailed stats
    priority_cols = ['Position_orientation', 'Exam_orientation', 'Exam_method', 'Exam_special']
    for part, _ in overall_counter.most_common():
        lines.append(f"\n### 部位: {part}")
        # mask rows that contain this part
        mask = df['标准化部位'].fillna('').apply(lambda s: part in [p.strip() for p in str(s).split(',') if p.strip()])
        sub = df[mask]
        if sub.empty:
            lines.append("(无数据)")
            continue
        for col in priority_cols:
            # 每个单元里我们之前把可能有多个值拼成了以逗号分隔的字符串
            vals = sub[col].fillna('').apply(lambda s: [v.strip() for v in str(s).split(',') if v.strip()] if s != '' else [])
            c = Counter()
            for lst in vals:
                c.update(lst)
            lines.append(f"\n#### {col} 分布 (前 20)")
            lines.append("| 值 | 计数 |")
            lines.append("|---|---:|")
            for k, v in c.most_common(20):
                lines.append(f"| {k} | {v} |")

    md = "\n".join(lines)

    # print to console
    print(md)

    # save to file if requested
    if out_path is None:
        out_dir = DEFAULT_OUTPUT_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / 'report.md'
    else:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(md)

    print(f"\nMarkdown 报表已保存到: {out_path}")
    return md


# ---------- 采样函数（优先保证标准化部位分布，其次平衡其它四个属性） ----------
def sample_balanced(
    df,
    part_col='标准化部位',
    priority_cols=None,
    part_sum=500,
    random_state=42,
    child_ratio=0.15,
    elderly_ratio=0.25,
    age_col='年龄',
    gender_col='性别'
):
    """Return a sampled DataFrame trying to balance across standardized parts first, then other priority columns.

    Strategy (best-effort):
    - Compute unique standardized parts (splitting comma-separated entries).
    - For each part, sample up to part_sum rows (or all if fewer). Within a part, try to sample evenly across combinations of priority columns.
    - Prefer single-part rows; if insufficient, fill from multi-part rows.
    """
    random.seed(random_state)
    if priority_cols is None:
        priority_cols = ['Position_orientation', 'Exam_orientation', 'Exam_method', 'Exam_special']
    if part_sum is None:
        part_sum = MAX_SAMPLES_PER_PART

    def split_parts_set(cell):
        if pd.isna(cell) or cell == '':
            return []
        return [p.strip() for p in str(cell).split(',') if p.strip()]

    parts_series = df[part_col].fillna('').apply(split_parts_set)
    parts_list = sorted({p for sub in parts_series for p in sub})
    if not parts_list:
        return df.copy()

    def is_child_age(age):
        if age is None or pd.isna(age):
            return False
        try:
            return float(age) < 12
        except Exception:
            return False

    def is_elderly_age(age):
        if age is None or pd.isna(age):
            return False
        try:
            return float(age) > 65
        except Exception:
            return False

    def child_stage(age):
        if not is_child_age(age):
            return None
        try:
            a = float(age)
        except Exception:
            return None
        if a < 3:
            return '1-3'
        if a < 6:
            return '3-6'
        return '6-12'

    def normalize_gender(val):
        if val is None or pd.isna(val):
            return None
        s = str(val).strip().lower()
        if s in {'男', 'm', 'male', 'man', '1'}:
            return '男'
        if s in {'女', 'f', 'female', 'woman', '0'}:
            return '女'
        return None

    def ensure_priority_cols(subgrp):
        for c in priority_cols:
            if c not in subgrp.columns:
                subgrp[c] = ''
        return subgrp

    def build_priority_groups(subgrp):
        subgrp = ensure_priority_cols(subgrp.copy())
        return list(subgrp.groupby(priority_cols).groups.values())

    def round_robin_pick(groups, k):
        if k <= 0:
            return set()
        groups = [list(g) for g in groups if len(g) > 0]
        if not groups:
            return set()
        selected = set()
        group_count = len(groups)
        idx = 0
        while len(selected) < k and group_count > 0:
            g = groups[idx % group_count]
            remaining = [i for i in g if i not in selected]
            if remaining:
                selected.add(random.choice(remaining))
            else:
                groups.pop(idx % group_count)
                group_count = len(groups)
                if group_count == 0:
                    break
                continue
            idx += 1
        return selected

    def select_gender_balanced(subgrp, k):
        if k <= 0 or subgrp.empty:
            return set()
        if gender_col not in subgrp.columns:
            return set(random.sample(list(subgrp.index), min(len(subgrp), k)))

        genders = subgrp[gender_col].apply(normalize_gender)
        male_idx = subgrp.index[genders == '男'].tolist()
        female_idx = subgrp.index[genders == '女'].tolist()
        other_idx = subgrp.index[genders.isna()].tolist()

        target_male = k // 2
        target_female = k - target_male

        selected = set()
        if male_idx:
            selected.update(random.sample(male_idx, min(len(male_idx), target_male)))
        if female_idx:
            selected.update(random.sample(female_idx, min(len(female_idx), target_female)))

        remaining = k - len(selected)
        if remaining > 0:
            pool = list(set(male_idx + female_idx + other_idx) - selected)
            if pool:
                selected.update(random.sample(pool, min(len(pool), remaining)))
        return selected

    def pick_child_stage_balanced(child_df, k):
        if k <= 0 or child_df.empty:
            return set()
        stage_bins = {'1-3': [], '3-6': [], '6-12': []}
        for idx, age in child_df[age_col].items():
            stage = child_stage(age)
            if stage:
                stage_bins[stage].append(idx)
        groups = [v for v in stage_bins.values() if v]
        if not groups:
            return set()
        return round_robin_pick(groups, k)

    def allocate_age_targets(total, child_avail, elderly_avail, adult_avail):
        desired_child = int(round(total * child_ratio))
        desired_elderly = int(round(total * elderly_ratio))
        desired_adult = total - desired_child - desired_elderly

        child_target = min(child_avail, desired_child)
        elderly_target = min(elderly_avail, desired_elderly)
        adult_target = min(adult_avail, desired_adult)

        remaining = total - (child_target + elderly_target + adult_target)
        if remaining > 0:
            buckets = [
                ('adult', adult_avail - adult_target),
                ('child', child_avail - child_target),
                ('elderly', elderly_avail - elderly_target)
            ]
            while remaining > 0:
                progressed = False
                for name, cap in buckets:
                    if cap > 0:
                        if name == 'adult':
                            adult_target += 1
                        elif name == 'child':
                            child_target += 1
                        else:
                            elderly_target += 1
                        remaining -= 1
                        cap -= 1
                        progressed = True
                        if remaining == 0:
                            break
                if not progressed:
                    break
        return child_target, adult_target, elderly_target

    def pick_priority_balanced(subgrp, k):
        if k <= 0 or subgrp.empty:
            return set()
        groups = build_priority_groups(subgrp)
        selected = round_robin_pick(groups, k)
        remaining = k - len(selected)
        if remaining > 0:
            remaining_pool = list(set(subgrp.index.tolist()) - selected)
            if remaining_pool:
                selected.update(random.sample(remaining_pool, min(len(remaining_pool), remaining)))
        return selected

    def pick_combined(subgrp, k):
        if k <= 0 or subgrp.empty:
            return set()

        selected = pick_priority_balanced(subgrp, k)
        if len(selected) >= k:
            return selected

        remaining_pool = subgrp.loc[~subgrp.index.isin(selected)]
        if remaining_pool.empty:
            return selected
        remain = k - len(selected)

        if age_col in remaining_pool.columns:
            child_mask = remaining_pool[age_col].apply(is_child_age)
            elderly_mask = remaining_pool[age_col].apply(is_elderly_age)
            adult_mask = ~(child_mask | elderly_mask)

            child_df = remaining_pool[child_mask]
            elderly_df = remaining_pool[elderly_mask]
            adult_df = remaining_pool[adult_mask]

            child_target, adult_target, elderly_target = allocate_age_targets(
                remain, len(child_df), len(elderly_df), len(adult_df)
            )

            child_pick = pick_child_stage_balanced(child_df, child_target)
            elderly_pick = select_gender_balanced(elderly_df, elderly_target)
            adult_pick = select_gender_balanced(adult_df, adult_target)

            selected.update(child_pick)
            selected.update(elderly_pick)
            selected.update(adult_pick)

        remaining = k - len(selected)
        if remaining > 0:
            remaining_pool = subgrp.loc[~subgrp.index.isin(selected)]
            selected.update(select_gender_balanced(remaining_pool, remaining))

        return selected

    sampled_idx = set()
    for part in tqdm(parts_list):
        mask = parts_series.apply(lambda lst: part in lst)
        group = df[mask].copy()
        if group.empty:
            continue
        n = min(len(group), part_sum)

        def is_single_part(cell):
            if pd.isna(cell) or cell == '':
                return False
            parts = [p.strip() for p in str(cell).split(',') if p.strip()]
            return len(parts) == 1

        single_group = group[group[part_col].apply(is_single_part)]
        multi_group = group[~group.index.isin(single_group.index)]

        selected_in_part = set()
        if not single_group.empty:
            selected_in_part.update(pick_combined(single_group, n))

        if len(selected_in_part) < n and not multi_group.empty:
            remaining = n - len(selected_in_part)
            selected_in_part.update(pick_combined(multi_group, remaining))

        sampled_idx.update(selected_in_part)

    return df.loc[sorted(sampled_idx)]


def write_sample_stats(sampled_df, out_path: str = None, breast_df=None):
    """Write sampling statistics (per-part counts, single-part ratio, priority-col distributions) to a markdown file.

    Saves to `output/sample_stats.md` by default.
    
    Args:
        sampled_df: 主要采样数据（DR设备样本）
        out_path: 输出文件路径
        breast_df: 乳房(MG设备)样本数据，用于年龄段统计
    
    Returns:
        The markdown string.
    """
    if sampled_df is None or sampled_df.empty:
        md = "# 采样结果统计\n\n(无采样数据)"
        print(md)
        if out_path is None:
            out_dir = DEFAULT_OUTPUT_DIR
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / 'sample_stats.md'
        else:
            out_path = Path(out_path)
            out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(md)
        print(f"\n采样统计已保存到: {out_path}")
        return md

    def split_parts(cell):
        if pd.isna(cell) or cell == '':
            return []
        return [p.strip() for p in str(cell).split(',') if p.strip()]

    lines = ["# 采样结果统计"]
    total_samples = len(sampled_df)
    parts_series = sampled_df['标准化部位'].fillna('').apply(split_parts)
    single_part_count = sum(1 for x in parts_series if len(x) == 1)
    lines.append(f"- 采样总数: {total_samples}")
    lines.append(f"- 单部位样本数: {single_part_count} (占比 {single_part_count / total_samples:.2%})")

    part_counter = Counter()
    for parts in parts_series:
        part_counter.update(parts)
    lines.append("\n## 采样-标准化部位分布")
    lines.append("| 部位 | 计数 |")
    lines.append("|---|---:|")
    for part, cnt in part_counter.most_common():
        lines.append(f"| {part} | {cnt} |")

    def is_child_age(age):
        if age is None or pd.isna(age):
            return False
        try:
            return float(age) < 12
        except Exception:
            return False

    def is_elderly_age(age):
        if age is None or pd.isna(age):
            return False
        try:
            return float(age) > 65
        except Exception:
            return False

    def normalize_gender(val):
        if val is None or pd.isna(val):
            return None
        s = str(val).strip().lower()
        if s in {'男', 'm', 'male', 'man', '1'}:
            return '男'
        if s in {'女', 'f', 'female', 'woman', '0'}:
            return '女'
        return None

    # per-part child proportion
    lines.append("\n## 采样-部位儿童占比")
    lines.append("| 部位 | 儿童数 | 总数 | 儿童占比 |")
    lines.append("|---|---:|---:|---:|")
    for part, _ in part_counter.most_common():
        mask = sampled_df['标准化部位'].fillna('').apply(
            lambda s: part in [p.strip() for p in str(s).split(',') if p.strip()]
        )
        sub = sampled_df[mask]
        total = len(sub)
        if total == 0 or '年龄' not in sampled_df.columns:
            child_count = 0
            ratio = 0
        else:
            child_count = int(sub['年龄'].apply(is_child_age).sum())
            ratio = child_count / total
        lines.append(f"| {part} | {child_count} | {total} | {ratio:.2%} |")

    # overall age distribution
    lines.append("\n## 采样-总体年龄段占比")
    lines.append("| 年龄段 | 计数 | 占比 |")
    lines.append("|---|---:|---:|")
    if '年龄' in sampled_df.columns:
        child_total = int(sampled_df['年龄'].apply(is_child_age).sum())
        elderly_total = int(sampled_df['年龄'].apply(is_elderly_age).sum())
        adult_total = total_samples - child_total - elderly_total
        lines.append(f"| 儿童 | {child_total} | {child_total / total_samples:.2%} |")
        lines.append(f"| 成年 | {adult_total} | {adult_total / total_samples:.2%} |")
        lines.append(f"| 老年 | {elderly_total} | {elderly_total / total_samples:.2%} |")
    else:
        lines.append("| 儿童 | 0 | 0.00% |")
        lines.append("| 成年 | 0 | 0.00% |")
        lines.append("| 老年 | 0 | 0.00% |")

    # per-part age distribution
    lines.append("\n## 采样-部位年龄段占比")
    lines.append("| 部位 | 儿童数 | 成年数 | 老年数 | 儿童占比 | 成年占比 | 老年占比 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for part, _ in part_counter.most_common():
        mask = sampled_df['标准化部位'].fillna('').apply(
            lambda s: part in [p.strip() for p in str(s).split(',') if p.strip()]
        )
        sub = sampled_df[mask]
        total = len(sub)
        if total == 0 or '年龄' not in sampled_df.columns:
            child_count = adult_count = elderly_count = 0
            child_ratio = adult_ratio = elderly_ratio = 0
        else:
            child_count = int(sub['年龄'].apply(is_child_age).sum())
            elderly_count = int(sub['年龄'].apply(is_elderly_age).sum())
            adult_count = total - child_count - elderly_count
            child_ratio = child_count / total
            adult_ratio = adult_count / total
            elderly_ratio = elderly_count / total
        lines.append(
            f"| {part} | {child_count} | {adult_count} | {elderly_count} | "
            f"{child_ratio:.2%} | {adult_ratio:.2%} | {elderly_ratio:.2%} |"
        )

    # overall gender distribution
    lines.append("\n## 采样-总体性别比例")
    lines.append("| 性别 | 计数 | 占比 |")
    lines.append("|---|---:|---:|")
    if '性别' in sampled_df.columns:
        genders = sampled_df['性别'].apply(normalize_gender)
        male_total = int((genders == '男').sum())
        female_total = int((genders == '女').sum())
        denom = max(1, male_total + female_total)
        lines.append(f"| 男 | {male_total} | {male_total / denom:.2%} |")
        lines.append(f"| 女 | {female_total} | {female_total / denom:.2%} |")
    else:
        lines.append("| 男 | 0 | 0.00% |")
        lines.append("| 女 | 0 | 0.00% |")

    # per-part gender distribution
    lines.append("\n## 采样-部位性别比例")
    lines.append("| 部位 | 男 | 女 | 男占比 | 女占比 |")
    lines.append("|---|---:|---:|---:|---:|")
    for part, _ in part_counter.most_common():
        mask = sampled_df['标准化部位'].fillna('').apply(
            lambda s: part in [p.strip() for p in str(s).split(',') if p.strip()]
        )
        sub = sampled_df[mask]
        if sub.empty or '性别' not in sampled_df.columns:
            male_count = female_count = 0
            male_ratio = female_ratio = 0
        else:
            genders = sub['性别'].apply(normalize_gender)
            male_count = int((genders == '男').sum())
            female_count = int((genders == '女').sum())
            denom = max(1, male_count + female_count)
            male_ratio = male_count / denom
            female_ratio = female_count / denom
        lines.append(
            f"| {part} | {male_count} | {female_count} | {male_ratio:.2%} | {female_ratio:.2%} |"
        )

    # 乳房样本年龄段分布统计
    if breast_df is not None and not breast_df.empty and '年龄' in breast_df.columns:
        lines.append("\n## 采样-乳房样本年龄段分布 (20岁以上)")
        lines.append("| 年龄段 | 计数 | 占比 |")
        lines.append("|---|---:|---:|")
        
        age_groups = breast_df['年龄'].apply(get_age_group)
        group_counts = age_groups.value_counts().sort_index()
        total_breast = len(breast_df)
        
        for group, count in group_counts.items():
            if group:  # 排除None
                ratio = count / total_breast if total_breast > 0 else 0
                lines.append(f"| {group}岁 | {count} | {ratio:.2%} |")
        
        lines.append(f"| **合计** | **{total_breast}** | **100%** |")
        
        # 添加年龄段分布均衡性评估
        lines.append("\n### 年龄段均衡性说明")
        lines.append(f"- 乳房样本总数: {total_breast}")
        if len(group_counts) > 0:
            avg_count = group_counts.mean()
            lines.append(f"- 平均每年龄段样本数: {avg_count:.1f}")
            min_count = group_counts.min()
            max_count = group_counts.max()
            lines.append(f"- 最少年龄段样本数: {min_count}")
            lines.append(f"- 最多年龄段样本数: {max_count}")
            if avg_count > 0:
                balance_ratio = min_count / avg_count
                lines.append(f"- 均衡度(最小值/平均值): {balance_ratio:.2%}")

    # overall distributions for priority columns in sampled data
    priority_cols = ['Position_orientation', 'Exam_orientation', 'Exam_method', 'Exam_special']
    for col in priority_cols:
        vals = sampled_df[col].fillna('').apply(lambda s: [v.strip() for v in str(s).split(',') if v.strip()] if s != '' else [])
        c = Counter()
        for lst in vals:
            c.update(lst)
        lines.append(f"\n## 采样-{col} 分布 (前 20)")
        lines.append("| 值 | 计数 |")
        lines.append("|---|---:|")
        for k, v in c.most_common(20):
            lines.append(f"| {k} | {v} |")

    md = "\n".join(lines)
    print(md)

    if out_path is None:
        out_dir = DEFAULT_OUTPUT_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / 'sample_stats.md'
    else:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(md)

    print(f"\n采样统计已保存到: {out_path}")
    return md


def write_part_exam_orientation(sampled_df, out_path: str = None):
    """按标准化部位汇总 Exam_orientation 的所有可能取值并保存为 JSON。

    Args:
        sampled_df: 采样后的数据集
        out_path: 输出文件路径，默认 output/part_exam_orientation.json
    """
    if sampled_df is None or sampled_df.empty:
        data = {}
    else:
        if '标准化部位' not in sampled_df.columns or 'Exam_orientation' not in sampled_df.columns:
            data = {}
        else:
            def split_parts(cell):
                if pd.isna(cell) or cell == '':
                    return []
                return [p.strip() for p in str(cell).split(',') if p.strip()]

            def split_values(cell):
                if pd.isna(cell) or cell == '':
                    return []
                return [v.strip() for v in str(cell).split(',') if v.strip()]

            data = {}
            parts_series = sampled_df['标准化部位'].fillna('').apply(split_parts)
            for idx, parts in parts_series.items():
                if not parts:
                    continue
                values = split_values(sampled_df.at[idx, 'Exam_orientation'])
                if not values:
                    continue
                for part in parts:
                    if part not in data:
                        data[part] = []
                    for v in values:
                        if v not in data[part]:
                            data[part].append(v)

    if out_path is None:
        out_dir = DEFAULT_OUTPUT_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / 'part_exam_orientation.json'
    else:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=4)

    print(f"\nExam_orientation 映射已保存到: {out_path}")
    return data

def get_age_group(age):
    """获取年龄段分组，用于20岁以上每10岁分组
    
    Returns:
        str: 年龄段字符串，如 '20-30', '30-40' 等
        None: 如果年龄小于20岁或无效
    """
    if age is None or pd.isna(age):
        return None
    try:
        a = float(age)
    except Exception:
        return None
    if a < 20:
        return None
    # 20岁以上每10岁分组
    lower = (int(a) // 10) * 10
    upper = lower + 10
    return f"{lower}-{upper}"


def sample_breast_by_age(breast_df, part_sum=800, random_state=42, age_col='年龄'):
    """对乳房样本按年龄段进行均衡抽样
    
    策略：
    - 20岁以上每10岁为一个年龄段
    - 在每个年龄段内均衡抽样
    - 如果某年龄段样本不足，剩余名额分配给其他年龄段
    """
    random.seed(random_state)
    
    if breast_df.empty:
        return breast_df.copy()
    
    # 添加年龄段分组
    breast_df = breast_df.copy()
    breast_df['age_group'] = breast_df[age_col].apply(get_age_group)
    
    # 统计各年龄段样本数
    age_groups = breast_df['age_group'].value_counts().to_dict()
    valid_groups = {k: v for k, v in age_groups.items() if k is not None}
    
    if not valid_groups:
        # 没有有效的年龄段数据，直接随机抽样
        if len(breast_df) <= part_sum:
            return breast_df.drop(columns=['age_group'])
        return breast_df.sample(n=part_sum, random_state=random_state).drop(columns=['age_group'])
    
    # 计算每个年龄段的目标样本数
    num_groups = len(valid_groups)
    base_per_group = part_sum // num_groups
    remainder = part_sum % num_groups
    
    selected_idx = set()
    remaining_quota = 0
    
    # 先按基础配额抽取
    sorted_groups = sorted(valid_groups.keys())
    for i, group in enumerate(sorted_groups):
        group_df = breast_df[breast_df['age_group'] == group]
        target = base_per_group + (1 if i < remainder else 0)
        
        if len(group_df) <= target:
            # 该年龄段样本不足，全部选取，记录剩余配额
            selected_idx.update(group_df.index.tolist())
            remaining_quota += target - len(group_df)
        else:
            # 随机抽取目标数量
            chosen = random.sample(list(group_df.index), target)
            selected_idx.update(chosen)
    
    # 如果还有剩余配额，从所有未选中的样本中补充
    if remaining_quota > 0:
        remaining_df = breast_df[~breast_df.index.isin(selected_idx)]
        remaining_valid = remaining_df[remaining_df['age_group'].notna()]
        if len(remaining_valid) > 0:
            extra = min(len(remaining_valid), remaining_quota)
            chosen = random.sample(list(remaining_valid.index), extra)
            selected_idx.update(chosen)
    
    result = breast_df.loc[sorted(selected_idx)].drop(columns=['age_group'])
    return result


def get_years_int(age_str:str):
    """Parse various age string formats and return years according to rules:

    - If a year value appears (e.g. '10岁', '10 years', '1y'), return the integer number of years (truncate if necessary).
    - Else if months appear (e.g. '1 M', '3个月', '1月3天'), return months/12 as a float.
    - Else if only weeks/days appear (e.g. '1 Day', '1 天'), return 0.
    - If empty/invalid, return None.

    Examples:
    - '1 M' or '1月3天' -> 1/12 (≈0.0833333)
    - '1 Day' or '1 天' -> 0
    - '10岁3个月' or '1 years 3 month' -> 10
    """
    if age_str is None:
        return None
    s = str(age_str).strip()
    if s == '' or s.lower() in {'nan', 'none'}:
        return None

    low = s.lower()

    # Check for year patterns first (explicit year units)
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:y|yr|yrs|year|years|年|岁|歲)", low, flags=re.I)
    if m:
        try:
            y = float(m.group(1))
            return int(y)
        except Exception:
            pass

    # If no explicit years, check months (may appear as '1 M', '1月', '个月')
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:m|mo|mos|month|months|月|个月)", low, flags=re.I)
    if m:
        try:
            months = float(m.group(1))
            return months / 12.0
        except Exception:
            pass

    # Weeks or days -> treat as 0 years
    if re.search(r"\d+\s*(?:w|wk|wks|week|weeks|周|星期)", low, flags=re.I) or re.search(r"\d+\s*(?:d|day|days|天|日)", low, flags=re.I):
        return 0

    # Fallback: if the string is purely digits, assume years
    m = re.match(r"^\s*(\d+)\s*$", s)
    if m:
        return int(m.group(1))

    # As a last resort, try to extract the first number and treat it as years
    m = re.search(r"(\d+)", s)
    if m:
        return int(m.group(1))

    return None

def main():
    part_sum = 800  # 定义每个部位的样本数
    
    combined_df = merge_excel_files()
    combined_df=combined_df[combined_df['检查日期'].notna()]
    combined_df['检查日期'] = pd.to_datetime(combined_df['检查日期'], errors='coerce')
    combined_df = combined_df.sort_values(by='检查日期', ascending=True)
    combined_df=combined_df[combined_df['结论'].notna()]
    combined_df['标准化部位']=combined_df['标准化部位'].str.replace('骶椎,尾椎','骶尾椎')
    combined_df=combined_df[combined_df['标准化部位'].str.find(',')==-1]
    combined_df['年龄'] = combined_df['年龄'].apply(get_years_int)
    # call parser on the whole combined_df so downstream code can use new columns
    if '部位详情' in combined_df.columns:
        combined_df = parse_part_details_column(combined_df, '部位详情')

    # Step 1: 处理乳房(MG设备)数据 - 从MG设备中随机抽取part_sum个样本
    # MG是乳腺X线摄影设备，标准化部位为"乳房"
    DR_breast = pd.read_excel("radiology_data/MG_data_match.xlsx", dtype={'影像号': str})
    DR_breast=DR_breast[DR_breast['结论'].notna()]
    DR_breast=DR_breast[DR_breast['标准化部位'].str.find(',')==-1]
    DR_breast['年龄'] = DR_breast['年龄'].apply(get_years_int)
    print(f"MG设备(乳房)原始样本数: {len(DR_breast)}")
    
    if len(DR_breast) > 0:
        # 按年龄段均衡抽样
        sampled_breast = sample_breast_by_age(DR_breast, part_sum=part_sum, random_state=42)
        print(f"乳房样本按年龄段均衡抽样后: {len(sampled_breast)}")
        
        # 打印乳房样本的年龄段分布
        if '年龄' in sampled_breast.columns and not sampled_breast.empty:
            age_groups = sampled_breast['年龄'].apply(get_age_group).value_counts().sort_index()
            print("乳房样本年龄段分布:")
            for group, count in age_groups.items():
                if group:
                    print(f"  {group}岁: {count}个")
    else:
        sampled_breast = pd.DataFrame()
        print("警告: 未找到MG设备(乳房)的样本")
    
    # Step 2: 从combined_df中移除乳房(MG设备)的样本
    combined_df = combined_df[combined_df['标准化部位'] != '乳房'].copy()
    
    # DR_df = combined_df[(combined_df['设备'] == 'DR') & (combined_df['检查日期'] > pd.Timestamp('2025-06-01'))]  # 只保留DR设备且检查日期在2025年6月1日之后的记录
    DR_df = combined_df[(combined_df['设备'] == 'DR')]
    # Ensure parsed columns exist on the DR subset
    df = parse_part_details_column(DR_df.copy(), '部位详情')

    # Step 3: 运行并输出报表与采样结果
    sampled_df = sample_balanced(df,priority_cols=['Position_orientation'], part_sum=part_sum)
    
    # Step 4: 将乳房样本添加到采样结果中
    if not sampled_breast.empty:
        sampled_df = pd.concat([sampled_df, sampled_breast], ignore_index=True)
        print(f"添加乳房样本后总采样数: {len(sampled_df)}")
    
    # 将总体报表写入 report.md
    print_markdown_report(df)
    # 将采样统计单独写入 sample_stats.md (包含乳房样本和年龄段统计)
    write_sample_stats(sampled_df, breast_df=sampled_breast)
    # 输出每个部位的 Exam_orientation 取值集合
    write_part_exam_orientation(sampled_df)
    # 输出采样结果文件
    out_dir = DEFAULT_OUTPUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / 'selected_samples.xlsx'
    sampled_df.to_excel(out_file, index=False)
    print(f"\n采样已保存到: {out_file}，采样条数: {len(sampled_df)}")
if __name__ == "__main__":
    main()