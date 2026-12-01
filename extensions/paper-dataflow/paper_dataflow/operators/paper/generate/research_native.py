"""Expose the independent research SFT operators to DataFlow/WebUI discovery."""
from paper_dataflow.research_sft.native_ops import (
    ResearchPaperCatalog, ResearchPreparedEvidenceLoader, ResearchEvidenceChunker,
    ResearchEvidenceIndexer, ResearchTaskPacketBuilder, ResearchCandidateParser,
    ResearchEvidenceNumericCheck, ResearchPreReviewBatchBuilder, ResearchPreReviewParser,
    ResearchAnswerRefiner, ResearchFinalReviewBatchBuilder, ResearchFinalReviewParser,
    ResearchDedupQuotaSelector, ResearchApprovedSamplesLoader, ResearchAlpacaExporter,
)

from paper_dataflow.research_sft.compact_review import ResearchQualityScoreParser
