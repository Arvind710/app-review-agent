from typing import Optional
from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import ArtifactRecord

class IdempotencyManager:
    def __init__(self, storage: Storage):
        self.storage = storage

    def get_published_id(self, artifact_type: str, iso_week: str) -> Optional[str]:
        artifact_id = f"{artifact_type}_{iso_week}"
        artifact = self.storage.get_artifact(artifact_id)
        if artifact:
            return artifact.content
        return None

    def save_published_id(self, artifact_type: str, iso_week: str, run_id: str, published_id: str):
        artifact_id = f"{artifact_type}_{iso_week}"
        new_artifact = ArtifactRecord(
            artifact_id=artifact_id,
            run_id=run_id,
            artifact_type=artifact_type,
            content=published_id
        )
        self.storage.save_artifact(new_artifact)
