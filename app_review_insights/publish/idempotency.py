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


def mark_delivered(storage: Storage, iso_week: str, run_id: str, when: str) -> None:
    """Record that `iso_week`'s pulse reached the Doc and the inbox. Holds no ids, so
    it survives the public snapshot (which drops Doc and draft ids) and still stops a
    second delivery when a run starts from the snapshot."""
    storage.save_artifact(ArtifactRecord(artifact_id=f"delivered_{iso_week}", run_id=run_id,
                                         artifact_type="delivered", content=when))


def already_delivered(storage: Storage, iso_week: str) -> bool:
    """True once a week's pulse has been published and emailed. Weeks delivered before
    the marker existed count too, when both their Doc and draft records are present."""
    if storage.get_artifact(f"delivered_{iso_week}"):
        return True
    return bool(storage.get_artifact(f"google_doc_id_{iso_week}")
                and storage.get_artifact(f"gmail_draft_id_{iso_week}"))
