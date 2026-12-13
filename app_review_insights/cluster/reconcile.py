import logging
from typing import Dict, List, Optional

from pydantic import BaseModel

from app_review_insights.llm.errors import GroqBudgetExceeded

logger = logging.getLogger(__name__)

# Reserved label for reviews that match no theme. It is bookkeeping, not a
# theme: the dashboard reports it as a coverage number and excludes it from
# priority ranking and alerting.
UNTHEMED_LABEL = "Unthemed"

class LabelResponse(BaseModel):
    label: str

class ReviewAssignment(BaseModel):
    index: int
    label: str

class BatchClassification(BaseModel):
    assignments: List[ReviewAssignment]

def propose_label(sample_texts: List[str], taxonomy: List[str], groq_client=None) -> Optional[str]:
    """
    Propose a new label for a cluster of reviews using an LLM.
    This is called when a cluster's centroid is too far from existing taxonomy themes.
    
    Returns:
        A string label, or None if the call fails/is deferred.
    """
    if not groq_client:
        return None
    logger.info("Attempting to propose novel theme label via Groq.")
        
    system_prompt = (
        "You are an expert app store review analyst. You will be provided with a cluster of user reviews that do not fit nicely into our existing taxonomy: "
        f"{', '.join(taxonomy)}.\n"
        "Your task is to propose a single short, concise label (2-4 words maximum) that best categorizes this cluster.\n"
        "Rules for the label:\n"
        "1. Name the concrete USER PROBLEM AREA (the feature or workflow that is failing), "
        "never a vague experience adjective. Good: 'Withdrawal Delays', 'OTP Login Failures', 'KYC Verification Stuck'. "
        "Bad: 'User Experience', 'Trading Experience', 'App Issues', 'General Feedback'.\n"
        "2. The label MUST be clearly distinguishable from every existing taxonomy label listed above — "
        "if the cluster really belongs to one of those, do not invent a near-synonym for it.\n"
        "3. Filler words ('issues', 'problems', 'experience') may appear only alongside a concrete "
        "feature noun (e.g. 'Chart Loading Issues' is fine; 'App Issues' is not).\n"
        "4. Given the same cluster twice, produce the same label — prefer the most obvious, specific "
        "noun phrase over creative variation.\n"
        "Ensure it is capitalized like a title. Provide the output in JSON format with a 'label' field."
    )
    
    user_prompt = "Here is a sample of the reviews in this new cluster:\n" + "\n".join(f'- "{text}"' for text in sample_texts)
    
    try:
        response = groq_client.generate_structured(system_prompt, user_prompt, LabelResponse)
        return response.label
    except GroqBudgetExceeded:
        raise  # the cluster stage defers; a partial taxonomy would skew the week
    except Exception as e:
        logger.error(f"Failed to propose label: {e}")
        return None


def classify_reviews(
    texts_by_index: Dict[int, str],
    allowed_labels: List[str],
    groq_client,
    batch_size: int = 12,
    max_chars: int = 150,
    on_batch=None,
) -> Dict[int, str]:
    """
    Classify individual reviews into one of `allowed_labels` via the LLM.
    Used for reviews the keyword matcher couldn't place (short/Hinglish/vague).

    Returns {index: label} only for reviews confidently assigned to an allowed
    label; everything else stays out (i.e. remains unthemed). Batches are sized
    to fit the per-minute token budget; failures skip the batch, never raise.
    """
    if not groq_client or not texts_by_index:
        return {}

    system_prompt = (
        "You classify app store reviews for a stock trading / investment app into themes.\n"
        f"Allowed themes: {', '.join(allowed_labels)}.\n"
        "Reviews may be in English, Hindi, or Hinglish (Hindi in Latin script).\n"
        "For each review, pick the single best-fitting theme from the allowed list. "
        f"If none fits (pure greetings, gibberish, or content-free praise/complaints), use '{UNTHEMED_LABEL}'.\n"
        "Respond with JSON: {\"assignments\": [{\"index\": <int>, \"label\": \"<theme>\"}, ...]} "
        "covering every review exactly once."
    )

    results: Dict[int, str] = {}
    indices = sorted(texts_by_index)
    for start in range(0, len(indices), batch_size):
        batch = indices[start:start + batch_size]
        user_prompt = "\n".join(
            f'{idx}: "{texts_by_index[idx][:max_chars]}"' for idx in batch
        )
        try:
            response = groq_client.generate_structured(system_prompt, user_prompt, BatchClassification)
        except GroqBudgetExceeded:
            raise
        except Exception as e:
            logger.warning("classify_reviews batch failed (%d reviews skipped): %s", len(batch), e)
            continue
        batch_set = set(batch)
        got = {a.index: a.label for a in response.assignments
               if a.index in batch_set and a.label in allowed_labels}
        results.update(got)
        if on_batch:
            on_batch(got)  # persisted as it goes, so a budget stop loses no paid-for labels
    logger.info("classify_reviews: %d of %d residual reviews classified", len(results), len(indices))
    return results

