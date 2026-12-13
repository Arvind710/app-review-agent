from typing import List
from app_review_insights.config import Settings

class TaxonomyManager:
    def __init__(self, config: Settings):
        self.config = config

    def get_seed_taxonomy(self) -> List[str]:
        """Return the base seed taxonomy configured for the product."""
        return self.config.seed_taxonomy

    def get_combined_taxonomy(self, prior_labels: List[str] = None) -> List[str]:
        """
        Combine seed taxonomy with prior week's labels as hints for label stability.
        Duplicates are removed, order is preserved.
        """
        combined = list(self.get_seed_taxonomy())
        if prior_labels:
            for label in prior_labels:
                if label not in combined:
                    combined.append(label)
        return combined
