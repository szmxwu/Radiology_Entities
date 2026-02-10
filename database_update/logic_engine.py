from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from . import config
from .model_client import ModelClient

try:
    import Levenshtein  # type: ignore
except Exception:  # pragma: no cover
    Levenshtein = None


@dataclass
class RecordEntry:
    id: int
    accession_number: str
    report_field: str
    text_index: int
    orientation: str
    partlist: List[str]
    positive: int
    sentence: str
    modality: Optional[str] = None
    ground_truth: Optional[str] = None
    measure: Optional[float] = None
    percent: Optional[float] = None
    volume: Optional[float] = None


@dataclass
class SentenceGroup:
    report_field: str
    sentence: str
    text_index: int
    records: List[RecordEntry] = field(default_factory=list)


@dataclass
class ConclusionResult:
    quality_flag: int
    evidence_sentences: List[str] = field(default_factory=list)


class LogicEngine:
    def __init__(self, client: ModelClient) -> None:
        self.client = client

    def build_sentence_groups(
        self, rows: Sequence[RecordEntry]
    ) -> Tuple[List[SentenceGroup], List[SentenceGroup], Dict[Tuple[str, str], int]]:
        groups: Dict[Tuple[str, str], SentenceGroup] = {}
        sentence_index_map: Dict[Tuple[str, str], int] = {}

        for row in rows:
            row.orientation = row.orientation.strip()
            index_key = (row.report_field, row.sentence)
            sentence_index_map[index_key] = min(
                sentence_index_map.get(index_key, row.text_index), row.text_index
            )
            if row.positive <= 0 and row.report_field == "Conclusion":
                continue
            key = (row.report_field, row.sentence)
            group = groups.get(key)
            if group is None:
                group = SentenceGroup(
                    report_field=row.report_field,
                    sentence=row.sentence,
                    text_index=row.text_index,
                )
                groups[key] = group
            group.text_index = min(group.text_index, row.text_index)
            group.records.append(row)

        descriptions = [g for g in groups.values() if g.report_field == "description"]
        conclusions = [g for g in groups.values() if g.report_field == "Conclusion"]
        return descriptions, conclusions, sentence_index_map

    def cosine_similarity(self, a: Sequence[float], b: Sequence[float]) -> float:
        vec_a = np.array(a, dtype=np.float32)
        vec_b = np.array(b, dtype=np.float32)
        denom = np.linalg.norm(vec_a) * np.linalg.norm(vec_b)
        if denom == 0:
            return 0.0
        return float(np.dot(vec_a, vec_b) / denom)

    def orientation_match(self, a: str, b: str) -> bool:
        return not ((a == "左" and b == "右") or (a == "右" and b == "左"))

    def partlist_match(self, a: List[str], b: List[str]) -> bool:
        for item_a in a:
            for item_b in b:
                if item_a in item_b or item_b in item_a:
                    return True
        return False

    def record_pair_match(self, a: RecordEntry, b: RecordEntry) -> bool:
        if not self.orientation_match(a.orientation, b.orientation):
            return False
        return self.partlist_match(a.partlist, b.partlist)

    def sentence_pair_match(self, a: SentenceGroup, b: SentenceGroup) -> bool:
        for rec_a in a.records:
            for rec_b in b.records:
                if self.record_pair_match(rec_a, rec_b):
                    return True
        return False

    def expand_context(
        self,
        description: str,
        prev_sentence: Optional[str],
        next_sentence: Optional[str],
    ) -> str:
        context_parts = [description]
        context_a: List[str] = []
        next_clause_b: List[str] = []
        tags: List[str] = []

        if prev_sentence:
            context_a.append(prev_sentence)
            next_clause_b.append(description)
            tags.append("prev")
        if next_sentence:
            context_a.append(description)
            next_clause_b.append(next_sentence)
            tags.append("next")

        if context_a:
            results = self.client.predict_connections(context_a, next_clause_b)
            for tag, flag in zip(tags, results):
                if flag == 1:
                    if tag == "prev" and prev_sentence:
                        context_parts.insert(0, prev_sentence)
                    if tag == "next" and next_sentence:
                        context_parts.append(next_sentence)
        return " ".join(context_parts)

    def is_llm_affirmative(self, answer: str) -> bool:
        text = answer.strip().lower()
        if not text:
            return False
        positive_keys = ["yes", "是", "可以", "能够", "true", "肯定"]
        negative_keys = ["no", "否", "不是", "无法", "不能", "不符合"]
        if any(key in text for key in positive_keys):
            return True
        if any(key in text for key in negative_keys):
            return False
        return False

    def levenshtein_ratio(self, a: str, b: str) -> float:
        if Levenshtein is not None:
            return float(Levenshtein.ratio(a, b))
        # fallback for environments without python-Levenshtein
        import difflib

        return difflib.SequenceMatcher(None, a, b).ratio()

    def run_report(self, rows: Sequence[RecordEntry]) -> Dict[str, ConclusionResult]:
        descriptions, conclusions, sentence_index_map = self.build_sentence_groups(rows)
        if not conclusions:
            return {}

        all_sentences = list({g.sentence for g in descriptions + conclusions})
        embeddings = self.client.embed_texts(all_sentences)
        embedding_vectors = {
            sent: np.array(emb, dtype=np.float32)
            for sent, emb in zip(all_sentences, embeddings)
        }
        embedding_norms = {
            sent: float(np.linalg.norm(vec)) for sent, vec in embedding_vectors.items()
        }

        # desc_map = {d.sentence: d for d in descriptions}

        results: Dict[str, ConclusionResult] = {}

        for conclusion in conclusions:
            matched_descriptions: List[SentenceGroup] = []
            for description in descriptions:
                if self.sentence_pair_match(conclusion, description):
                    matched_descriptions.append(description)

            if not matched_descriptions:
                matched_descriptions = list(descriptions)
            candidate_sentences: List[str] = []
            for description in matched_descriptions:
                conclusion_vec = embedding_vectors[conclusion.sentence]
                description_vec = embedding_vectors[description.sentence]
                norm_c = embedding_norms[conclusion.sentence]
                norm_d = embedding_norms[description.sentence]
                if norm_c == 0 or norm_d == 0:
                    sim = 0.0
                else:
                    sim = float(np.dot(conclusion_vec, description_vec) / (norm_c * norm_d))
                if sim > config.SIMILARITY_THRESHOLD:
                    candidate_sentences.append(description.sentence)

            if not candidate_sentences:
                results[conclusion.sentence] = ConclusionResult(2, [])
                continue

            if len(candidate_sentences) == 1:
                evidence_sentences = [candidate_sentences[0]]
                grey_sentences: List[str] = []
            else:
                rerank_scores = self.client.rerank(
                    conclusion.sentence, candidate_sentences
                )
                evidence_sentences = []
                grey_sentences = []
                dominant_index: Optional[int] = None
                if len(rerank_scores) >= 2:
                    sorted_indices = sorted(
                        range(len(rerank_scores)),
                        key=lambda i: rerank_scores[i],
                        reverse=True,
                    )
                    top_idx = sorted_indices[0]
                    second_score = rerank_scores[sorted_indices[1]]
                    if (
                        rerank_scores[top_idx] - second_score
                        >= config.RERANK_DOMINANT_MARGIN
                    ):
                        dominant_index = top_idx

                for sentence, score in zip(candidate_sentences, rerank_scores):
                    if score > config.RERANK_HIGH:
                        evidence_sentences.append(sentence)
                    elif score < config.RERANK_LOW:
                        continue
                    else:
                        grey_sentences.append(sentence)

                if dominant_index is not None:
                    dominant_sentence = candidate_sentences[dominant_index]
                    if dominant_sentence not in evidence_sentences:
                        evidence_sentences.append(dominant_sentence)
                    grey_sentences = []

            if grey_sentences:
                prompts: List[str] = []
                for sentence in grey_sentences:
                    prev_sentence, next_sentence = self.find_neighbors(
                        sentence, sentence_index_map, report_field="description"
                    )
                    context_sentence = self.expand_context(
                        sentence, prev_sentence, next_sentence
                    )
                    prompts.append(
                        f"结论: {conclusion.sentence}\n"
                        f"描述: {context_sentence}\n"
                        "你是一名资深放射学医师，该描述是否是该结论的直接影像学依据？你必须仅回答 Yes 或 No。/no_think"
                    )

                answers = self.client.llm_judge_batch(prompts)
                for sentence, answer in zip(grey_sentences, answers):
                    if self.is_llm_affirmative(answer):
                        evidence_sentences.append(sentence)

            if evidence_sentences:
                evidence_sentences = sorted(
                    list(dict.fromkeys(evidence_sentences)),
                    key=lambda s: sentence_index_map.get(("description", s), 0),
                )
                aggregated_text = " ".join(evidence_sentences)
                ratio = self.levenshtein_ratio(aggregated_text, conclusion.sentence)
                if len(aggregated_text) < 5 or ratio > 0.8:
                    quality_flag = 1
                else:
                    quality_flag = 0
            else:
                quality_flag = 2

            results[conclusion.sentence] = ConclusionResult(
                quality_flag=quality_flag,
                evidence_sentences=evidence_sentences,
            )

        return results

    def find_neighbors(
        self,
        sentence: str,
        sentence_index_map: Dict[Tuple[str, str], int],
        report_field: str,
    ) -> Tuple[Optional[str], Optional[str]]:
        items = sorted(
            [
                (text, idx)
                for (field, text), idx in sentence_index_map.items()
                if field == report_field
            ],
            key=lambda x: x[1],
        )
        for idx, (text, _) in enumerate(items):
            if text == sentence:
                prev_sentence = items[idx - 1][0] if idx > 0 else None
                next_sentence = items[idx + 1][0] if idx + 1 < len(items) else None
                return prev_sentence, next_sentence
        return None, None
