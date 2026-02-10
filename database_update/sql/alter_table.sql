ALTER TABLE radiology_records
ADD COLUMN IF NOT EXISTS evidence_sentences TEXT[],
ADD COLUMN IF NOT EXISTS quality_flag SMALLINT DEFAULT 0;
