"""Register V3 names and historical compatibility names without modifying V2."""
from paper_dataflow.research_v3.operators import (
    ResearchV3PaperCatalog, ResearchV3EvidencePreparation,
    ResearchV3CandidateValidator, ResearchV3ReviewPublisher,
    PaperCatalogFilter, MinerUToEvidenceConverter, SFTTaskGenerator,
    GroundedSampleRefiner, SFTReviewBatchGenerator, ReviewedSampleExporter,
)
