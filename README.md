<!-- Link to Chinese README -->
[中文 README (README_CN.md)](README_CN.md)

# Radiology Entities Extraction Tool

This repository provides a Python toolset to extract anatomical entities ("keywords") and their associated disease descriptions ("illnesses") from Chinese radiology reports. The approach combines a knowledge-graph-driven lookup (Excel-based knowledge graph) with rule- and pattern-based sentence processing to produce structured outputs suitable for downstream analytics and annotation workflows.

## Key Features
- Text preprocessing: cleaning, synonym/abbreviation replacement, and range expansion (see `tools/medical_preprocessor.py`).
- Anatomical entity extraction: high-performance matching using a locally modified FlashText implementation (`flashtext/keyword.py`) via `Extract_Entities.Extract_Keywords`.
- Short-sentence segmentation: split long sentences into focused "virtual short sentences" to align entity anchors with local context.
- Orientation & attribute extraction: infer left/right/bilateral and other attributes from local context (`tools/Get_Attributes.py`).
- Illness description extraction: sentence-level grouping plus pattern-based extraction (`get_all_illness_descriptions`).
- Post-processing: positivity/negation detection, ambiguity resolution and entity merging (`tools/disambiguation.py`, `tools/entity_merge.py`).

## Design & Pipeline Overview
The main pipeline is orchestrated by `Extract_Entities.text_extrac_process` or `Extract_Entities.report_extrac_process` and contains these main stages:

1. Text preprocessing (sentence splitting, synonym replacement, medical-range expansion).
2. Load knowledge graph and build FlashText keyword processors (`config/knowledgegraph.xlsx`).
3. FlashText-based keyword matching to produce anchors with `partlist`, `axis`, and `start`/`end` positions.
4. Re-split long sentences into virtual short sentences and re-align entity offsets.
5. Extract orientation and group by short sentence to extract illness descriptions.
6. Post-processing (positivity detection, ambiguity resolution, entity merging) and output JSONL results.

## Prerequisites
- Python 3.8+ is recommended. Use a virtual environment (venv or conda).

## Quick Start

1) Clone the repository

```bash
git clone <repo-url>
cd Radiology_Entities
```

2) Create & activate a virtual environment, then install dependencies:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

3) Prepare configuration and knowledge graph

- `config/config.ini`: main configuration (sentence split rules, stop words, deny words, orientation lists, etc.).
- `config/knowledgegraph.xlsx`: the knowledge graph Excel used to populate the FlashText processors.

4) Run an example (process a JSONL of reports):

```bash
# Process a single file and write to result/
python report_process.py --input result/reports.jsonl --output result/extracted.jsonl
```

`report_process.py` supports parallel processing, sampling and other options — run `python report_process.py -h` for details.

## Files & Modules (summary)
- `Extract_Entities.py`: main extraction pipeline (processor construction, keyword extraction, short-sentence re-splitting, illness extraction).
- `report_process.py`: script entrypoint for batch processing with progress reporting and optional parallelism.
- `Entities_to_Doccano.py`: convert extraction output to Doccano annotation format.
- `tools/` directory contains helper modules:
  - `medical_preprocessor.py`: preprocessing, replacement rules loader (`ReplacementRules`), and `MedicalPreprocessor` class.
  - `medical_expander.py`: expands compressed medical ranges (e.g., spine/rib ranges).
  - `text_utils.py`: shared text utilities (cleaning, punctuation normalization, measurement detection, regex helpers).
  - `short_sentence_match.py`: matches short virtual sentences back to original long sentences and returns position and similarity.
  - `Knowlege_split.py`: split `knowledgegraph.xlsx` into text slices by top-level anatomical parts for easier inspection.
  - `Konwnlege_complete.py`: helper script that integrates with a (local) LLM to enrich knowledge graph nodes and repair JSON outputs.
  - `Get_Attributes.py`: orientation extraction and illness description extraction (`extract_orientation`, `get_all_illness_descriptions`).
  - `disambiguation.py`: ambiguity resolver (`AmbiguityResolver`) to disambiguate multi-candidate matches.
  - `entity_merge.py`: entity merger (`EntityMerger`) to deduplicate and merge parent/child nodes.
- `flashtext/keyword.py`: modified FlashText KeywordProcessor implementation used for fast dictionary matching.
- `config/` directory: contains configuration files and dictionaries (see next section).

## Configuration Files (config/)
The `config/` directory includes:

- `config.ini`: main rule-driven configuration file. Sections include `sentence`, `clean`, `positive`, `orientation`, `measure`, and many regex-driven rule sets that control behavior across modules.
- `knowledgegraph.xlsx` / `knowledgegraph_title.xlsx`: Excel knowledge graphs (one for body text, optional title-specific file). Each row contains hierarchical part columns (level 1..6), synonyms and axis coordinates.
- `replace.xlsx`, `replaceV0.xlsx`, `replaceV1.xlsx`, `replace_applytable.xlsx`, `replace_title.xlsx`: replacement rule spreadsheets used by `ReplacementRules` (direct replacements and regex rules, can be sheet/version/modality specific).
- `organs.json`: list of organ names and synonyms used as a supplement for matching and orientation inference.
- `ignore_reports.json`: rules to ignore certain reports by modality or anatomical part during batch processing.
- `Normal_measurement.xlsx`: reference table for normal measurement ranges (used by measurement-related logic).

## Tuning Recommendations
- Edit `config/config.ini` to tune `deny_words`, `tipwords`, `stop_pattern` and other patterns to change extraction sensitivity quickly.
- Add or update synonyms/coordinates in `config/knowledgegraph.xlsx` to directly expand coverage without code changes.

## Example
Input:

```text
左肺上叶见结节，伴轻度磨玻璃影。
```

Output (example):

```json
{
  "keyword": "左肺",
  "position": "肺/左肺",
  "orientation": "左",
  "illness": "结节, 伴轻度磨玻璃影"
}
```

## Dependencies
See `requirements.txt` for the project dependencies. Primary dependencies include: pandas, numpy, tqdm, pydantic, requests, python-dotenv, jsonrepair, etc.

## Contributing
Contributions are welcome via issues and pull requests. Please:
- Provide reproducible tests and example data when applicable.
- Include change notes for modifications to knowledge graphs (`.xlsx`) or `config.ini`.

## License
See the `LICENSE` file for license terms.

---
For implementation details, see `docs/entity_extraction.md` in this repository.

## Excel input format required by `report_process.py` (required columns)

`report_process.py` reads `.xlsx` files from the `radiology_data` directory and merges them into a single dataset. Each Excel file must contain the following columns (Chinese column names expected by the script):

- `描述` (Description): the main report text used for entity and illness extraction (string).
- `结论` (Conclusion): the report conclusion text (string). The script also uses this column for deduplication.
- `部位` (Study part): anatomical site of the exam (string), e.g. 'chest', 'right lung'.
- `性别` (Sex): patient sex (string). Optional but recommended (e.g. 'M'/'F' or '男'/'女').
- `影像号` (Image/Study ID): unique identifier for the study or image (used for traceability in outputs).
- `设备` (Modality/Device): imaging modality (e.g. 'CT', 'MR', 'DR', 'MG' or 'DX'). The script will normalize 'DX' to 'DR'.

Optional columns (if present, they will be preserved in output):

- `unique_id`: external unique id for the report; if not present the script will auto-generate `unique_id`.
- `applyTable`: application/order text (if available). The script currently uses an empty string for this field when not provided.

Note: After merging, the script calls `drop_duplicates("结论")` on the combined dataframe. Make sure `结论` contains the necessary distinguishing information to avoid accidental removal of distinct reports.
