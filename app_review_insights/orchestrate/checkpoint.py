import logging
from typing import Optional
from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import RunCheckpoint

logger = logging.getLogger(__name__)

STAGES = [
    "init",
    "ingest",
    "normalize",
    "window",
    "cluster",
    "summarize",
    "publish_doc",
    "publish_email",
    "done"
]

class RunManager:
    def __init__(self, storage: Storage):
        self.storage = storage

    def get_or_create_run(self, run_id: str, iso_week: str) -> RunCheckpoint:
        return self.storage.get_or_create_run(run_id, iso_week)

    def advance_stage(self, checkpoint: RunCheckpoint, new_stage: str, status: str = "completed", output_pointer: Optional[str] = None):
        checkpoint.stage = new_stage
        checkpoint.status = status
        checkpoint.output_pointer = output_pointer
        self.storage.record_checkpoint(checkpoint)
        logger.info(f"Run {checkpoint.run_id} advanced to stage {new_stage} with status {status}")

    def should_run_stage(self, checkpoint: RunCheckpoint, target_stage: str) -> bool:
        """Returns True if the target_stage should be executed."""
        if checkpoint.status == "failed" or checkpoint.status == "deferred":
            # If the current stage is the target stage and it failed/deferred, we should run it
            if checkpoint.stage == target_stage:
                return True
                
        current_idx = STAGES.index(checkpoint.stage)
        target_idx = STAGES.index(target_stage)
        
        # We run the target stage if it's AFTER the currently completed stage
        if checkpoint.status == "completed" or checkpoint.stage == "init":
            return target_idx > current_idx
            
        return target_idx >= current_idx
