from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT))

from database_update.logic_engine import LogicEngine, RecordEntry
from database_update.model_client import FakeModelClient


def test_logic_engine_happy_path():
    client = FakeModelClient(
        embeddings={
            "右肺结节": [1.0, 0.0],
            "右肺见结节": [1.0, 0.0],
        }
    )
    engine = LogicEngine(client)
    rows = [
        RecordEntry(
            id=1,
            accession_number="A1",
            report_field="description",
            text_index=1,
            orientation="右",
            partlist=["肺/右肺"],
            positive=1,
            sentence="右肺见结节",
        ),
        RecordEntry(
            id=2,
            accession_number="A1",
            report_field="Conclusion",
            text_index=2,
            orientation="右",
            partlist=["肺/右肺"],
            positive=1,
            sentence="右肺结节",
        ),
    ]

    result_map = engine.run_report(rows)
    result = result_map.get("右肺结节")
    assert result is not None
    assert result.evidence_sentences == ["右肺见结节"]
    assert result.quality_flag in (0, 1)


def test_orphan_conclusion():
    client = FakeModelClient(embeddings={"结论": [1.0, 0.0]})
    engine = LogicEngine(client)
    rows = [
        RecordEntry(
            id=1,
            accession_number="A2",
            report_field="Conclusion",
            text_index=1,
            orientation="",
            partlist=[""],
            positive=1,
            sentence="结论",
        ),
    ]
    result_map = engine.run_report(rows)
    result = result_map.get("结论")
    assert result is not None
    assert result.evidence_sentences == []
    assert result.quality_flag == 2
