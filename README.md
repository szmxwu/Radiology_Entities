<!-- Link to Chinese README -->
[中文 README (README_CN.md)](README_CN.md)

# Radiology Entities Extraction Tool

This repository provides a Python toolset to extract anatomical entities ("keywords") and their associated disease descriptions ("illnesses") from Chinese radiology reports. The approach combines a knowledge-graph-driven lookup (Excel-based knowledge graph) with rule- and pattern-based sentence processing to produce structured outputs suitable for downstream analytics and annotation workflows.

## Key Features
-- Clinical text normalization: cascade cleaning including punctuation normalization, case/synonym/abbreviation expansion, and anatomical-range expansion (see `tools/medical_preprocessor.py`).
-- High-throughput anatomical concept recognition: dictionary-driven exact and partial matching implemented with a customized FlashText KeywordProcessor for rapid identification of anatomical entities and synonyms (`flashtext/keyword.py`, invoked by `Extract_Entities.Extract_Keywords`).
-- Context-aware sentence segmentation: decomposition of long narrative sentences into "virtual short sentences" to localize entity mentions and reduce cross-entity context contamination.
-- Laterality and attribute inference: deterministic extraction of laterality (left/right/bilateral), orientation vectors and other localized attributes using rule- and regex-based heuristics (`tools/Get_Attributes.py`).
-- Pathology description extraction: grouping of tokens by short-sentence context and extraction of imaging findings and qualifiers (e.g., size, density, extent) via pattern-based rules (`get_all_illness_descriptions`).
-- Post-processing and normalization: negation/uncertainty detection, candidate disambiguation and hierarchical entity merging to produce consolidated findings suitable for analytics and annotation pipelines (`tools/disambiguation.py`, `tools/entity_merge.py`).
-- **Vectorized Search & Database Migration**: Automated migration of structured results from SQLite to PostgreSQL with integrated 1024-d embedding generation for the "Conclusion" field using local LLM APIs (`save_to_db.py`).
-- **Radiology Search Dashboard**: A modern Web interface (Flask + pgvector + Rerank) for semantic retrieval, similarity filtering, and large-scale asynchronous data export.

## Search and Export System
Built for large-scale clinical data analysis, the integrated search system (under `radiology_search/`) features:
- **Retrieve-then-Rerank**: Combines fast `pgvector` cosine similarity recall with high-accuracy `BGE-Reranker` refined scoring.
- **Threshold-based Filtering**: Supports similarity thresholding (1 - cosine_distance) to control precision/recall trade-offs.
- **Asynchronous Background Export**: Handles million-row requests by generating zipped Excel shards in background threads with real-time progress reporting.
- **Keyset Pagination**: Utilizes efficient cursor-based pagination (distance + ID) to maintain constant performance on 50M+ record datasets.

## Design and Processing Pipeline
The extraction workflow is implemented in `Extract_Entities.text_extrac_process` and `Extract_Entities.report_extrac_process`. The pipeline is designed for deterministic, reproducible information extraction from radiology narrative reports and follows these stages:

1. Clinical text normalization: sentence tokenization, punctuation normalization, synonym and abbreviation expansion, and medical-range expansion (e.g., vertebral/rib span expansion).
2. Knowledge base ingestion: load hierarchical anatomical lexicons from `config/knowledgegraph.xlsx` and initialize high-performance keyword processors.
3. Lexical matching: perform dictionary-driven matching to identify candidate anatomical mentions and record anchor metadata (hierarchical `partlist`, axis/co-ordinate hints, character `start`/`end` offsets).
4. Context localization: re-segment long narrative sentences into short-context windows ("virtual short sentences") and realign entity offsets to local contexts.
5. Attribute extraction: infer laterality, orientation, measurement values, and other local attributes within each short-context window and assemble candidate pathology descriptions.
6. Candidate consolidation: apply negation/uncertainty detection, ambiguity resolution, and hierarchical merging to produce final structured observations.
7. Serialization: write the final observations to JSONL for downstream analysis, annotation, or import into labeling tools.

## Prerequisites
- Python 3.8+ is recommended. Use a virtual environment (venv or conda).
- **For Search System**:
    - **PostgreSQL 15+** with the [pgvector](https://github.com/pgvector/pgvector) extension.
    - **AI Model APIs**: OpenAI-compatible endpoints for Embedding (BGE-M3) and Reranking (BGE-Reranker-v2-M3). Update `radiology_search/config.py` as needed.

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

# Migrate findings to PostgreSQL and vectorize
# Requirement: PostgreSQL instance with 'pgvector' extension enabled
python save_to_db.py

# Launch the Search Web UI (default: port 5000)
python app.py
```

`report_process.py` supports parallel processing, sampling and other options — run `python report_process.py -h` for details.

## Files and Modules (concise reference)
- `Extract_Entities.py`: core extraction engine — constructs processors, performs lexical matching, short-context segmentation, attribute extraction and observation assembly.
- `report_process.py`: batch processing CLI — merges input data sources, orchestrates parallel processing, and writes JSONL outputs with progress reporting.
- `save_to_db.py`: data migration tool (SQLite -> PostgreSQL) with automated 'Conclusion' field vectorization.
- `app.py`: Flask entry point for the Search dashboard.
- `radiology_search/`: Backend logic for the vector search system.
  - `db.py`: PostgreSQL/pgvector interaction with keyset pagination support.
  - `ai_client.py`: Client for local Embedding and Reranking models (OpenAI-compatible).
  - `search_service.py`: High-level search orchestration.
  - `export_task.py`: Background manager for large-scale export jobs.
- `Entities_to_Doccano.py`: exporter to Doccano-compatible annotation format.

Tools and utility modules (under `tools/`):
- `medical_preprocessor.py`: clinical text normalization utilities and `ReplacementRules` loader for deterministic synonym/regex replacements.
- `medical_expander.py`: expansion of compressed anatomical ranges (e.g., vertebral levels, rib ranges) into explicit discrete labels.
- `text_utils.py`: shared utilities for cleaning, punctuation normalization, measurement detection and regex helpers.
- `short_sentence_match.py`: mapping and scoring of virtual short sentences to original sentence offsets (used for re-alignment of anchors).
- `Knowlege_split.py`: utilities to slice and inspect the hierarchical knowledge graph by top-level anatomical partitions.
- `Konwnlege_complete.py`: optional augmentation utilities that can call a (local) language model to suggest knowledge-graph completions or repair malformed outputs.
- `Get_Attributes.py`: deterministic attribute and laterality extraction, and functions to construct pathology descriptions from local context (`extract_orientation`, `get_all_illness_descriptions`).
- `disambiguation.py`: candidate disambiguation heuristics (`AmbiguityResolver`) to resolve overlapping or nested matches.
- `entity_merge.py`: hierarchical merger (`EntityMerger`) to collapse duplicate or parent/child entities into consolidated observations.

- `flashtext/keyword.py`: customized FlashText KeywordProcessor optimized for bulk dictionary matching.
- `config/`: configuration and lexicon storage (see next section for details).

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

## Example (example clinical finding)
Input (Chinese report sentence):

```text
左肺上叶见结节，伴轻度磨玻璃影。
```

Structured output (illustrative):

```json
{
  "concept_id": "lung_upper_lobe",                    
  "anatomic_label": "lung_upper_lobe",
  "anatomic_hierarchy": [["thorax", "lung", "lung_upper_lobe"]],
  "laterality": "left",
  "finding_text": "pulmonary nodule with mild ground-glass opacity",
  "clinical_significance": "3=primary lesion;2=secondary involvement;1=incidental/age-related;0=normal",
  "source_short_sentence": "左肺上叶见结节，伴轻度磨玻璃影。",
  "measurement_mm": 4.0,
  "percent_change": 0.0,
  "volume_cm3": 0.0
}
```
Notes on field semantics:
- `concept_id`: canonical identifier for the matched anatomical concept (derived from the knowledge graph).
- `anatomic_label`: normalized anatomical label used for downstream grouping and analytics.
- `anatomic_hierarchy`: hierarchical path from top-level partition (e.g., `thorax`) down to the matched substructure.
- `laterality`: lateral orientation inferred from context (`left`/`right`/`bilateral`/`unspecified`).
- `finding_text`: concise English rendering of the imaging observation and associated qualifiers.
- `clinical_significance`: coarse-coded priority/etiology annotation used internally to flag likely primary lesions vs incidental findings.
- `source_short_sentence`: original short-context sentence from the report used to derive the finding (preserves original language).
- `measurement_mm`, `volume_cm3`, `percent_change`: numeric quantitative fields extracted when measurement expressions are present; units are millimeters and cubic centimeters respectively.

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

## Required spreadsheet input schema for `report_process.py`
`report_process.py` ingests `.xlsx` files from the `radiology_data` directory and performs a merge to create a unified processing corpus. The script currently expects Chinese column headers as listed below. Column values should be UTF-8 encoded strings where applicable.

Mandatory columns (Chinese headers expected by the current implementation):
- `描述` (Report Text): full narrative or body of the radiology report used as the primary source for entity and finding extraction. Prefer the complete untruncated description field.
- `结论` (Impression / Conclusion): the structured conclusion or clinical impression text. The pipeline uses this field for record-level deduplication and for rapid sampling; ensure it contains the essential discriminators for distinct studies.
- `部位` (Exam Site / Anatomic Region): free-text anatomical site of the examination (e.g., "胸部", "右肺"). This is used for coarse filtering and stratified processing.
- `性别` (Sex / Biological Sex): patient sex (e.g., "男"/"女" or "M"/"F"). Optional but recommended for downstream demographic stratification.
- `影像号` (Study ID / Accession): unique identifier for the imaging study or image instance; used for traceability in the output JSONL.
- `设备` (Modality): imaging modality (e.g., "CT", "MR", "DR", "MG", "DX"). The ingest logic will normalize certain synonyms (for example, "DX" → "DR").

Recommended optional columns (preserved if present):
- `unique_id`: The primary key of the `reports` table in the database, automatically generated as an `INTEGER PRIMARY KEY AUTOINCREMENT`.
- `applyTable`: ordering/application metadata (if present it will be carried through to output; otherwise an empty string is used).

Important processing note: during ingestion the code applies `drop_duplicates("结论")` to the merged dataframe to remove exact-duplicate impressions. To avoid unintended record loss, ensure that `结论` contains sufficient distinguishing text for distinct examinations.
