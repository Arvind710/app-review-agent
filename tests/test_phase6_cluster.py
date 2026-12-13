import pytest
from unittest.mock import patch
from app_review_insights.storage.models import ReviewRecord
from app_review_insights.config import Settings
from app_review_insights.cluster.taxonomy import TaxonomyManager
from app_review_insights.cluster.assign import ClusterAssigner
from app_review_insights.cluster.embed import LocalTfIdfEmbedder

@pytest.fixture
def base_config():
    config = Settings(app_id="123", groq_api_key="test", recipient_email="test@test.com", mcp_api_key="test")
    config.theme_cap = 5
    config.theme_reconcile_threshold = 0.5
    return config

@pytest.fixture
def taxonomy_manager(base_config):
    return TaxonomyManager(base_config)

@pytest.fixture
def assigner(base_config, taxonomy_manager):
    return ClusterAssigner(base_config, taxonomy_manager)

def generate_reviews(count: int, prefix="topic") -> list:
    reviews = []
    for i in range(count):
        reviews.append(ReviewRecord(
            review_id=f"rev_{i}",
            source="test",
            original_id=f"orig_{i}",
            title=f"{prefix} title {i}",
            text=f"{prefix} text details {i} something something",
            rating=5,
            review_date="2023-01-01",
            app_version="1.0",
            storefront="us",
            locale="en-US"
        ))
    return reviews

def test_cap_merge_to_5(assigner):
    """C2: Enforce <=5 themes even if input naturally forms more clusters."""
    # Generate 30 reviews split across 10 distinct "topics" (which TF-IDF will easily separate)
    reviews = []
    for i in range(10):
        reviews.extend(generate_reviews(3, prefix=f"distinct_topic_{i}"))
        
    themes = assigner.assign_themes(reviews, run_id="run_1")
    assert len(themes) <= 5

def test_n_less_than_k(assigner):
    """If there are fewer reviews than the cap (k), it should degrade gracefully."""
    reviews = generate_reviews(3)
    themes = assigner.assign_themes(reviews, run_id="run_1")
    assert len(themes) <= 3
    for theme in themes:
        assert theme.member_count > 0

def test_cluster_determinism(assigner):
    """Clusters must be identical across runs given the same seed/random state."""
    reviews = generate_reviews(20)
    
    themes1 = assigner.assign_themes(reviews, run_id="run_1")
    themes2 = assigner.assign_themes(reviews, run_id="run_2")
    
    assert len(themes1) == len(themes2)
    # Check that member assignments are identical
    ids1 = [set(t.member_review_ids) for t in themes1]
    ids2 = [set(t.member_review_ids) for t in themes2]
    
    # Sort lists of sets to compare
    ids1_sorted = sorted([sorted(list(s)) for s in ids1])
    ids2_sorted = sorted([sorted(list(s)) for s in ids2])
    
    assert ids1_sorted == ids2_sorted

def test_embedding_not_groq():
    """Embedding should use the local embedder and not call Groq."""
    embedder = LocalTfIdfEmbedder()
    with patch("requests.post") as mock_post:
        embedder.embed(["test one", "test two"])
        mock_post.assert_not_called()

@patch("app_review_insights.cluster.assign.propose_label")
def test_reconcile_fires_below_threshold(mock_propose, assigner):
    """Reconcile is only called if max similarity is below threshold."""
    # Set threshold very high so reconciliation is forced
    assigner.config.theme_reconcile_threshold = 0.99
    
    reviews = generate_reviews(10, prefix="completely_random_nonsense")
    mock_propose.return_value = "Mocked Novel Topic"
    
    themes = assigner.assign_themes(reviews, run_id="run_1")
    
    assert mock_propose.call_count > 0
    assert themes[0].label == "Mocked Novel Topic"

@patch("app_review_insights.cluster.assign.propose_label")
def test_reconcile_failure_fallback(mock_propose, assigner):
    """If reconcile fails (returns None), it falls back to a generic label."""
    assigner.config.theme_reconcile_threshold = 0.99
    mock_propose.return_value = None
    
    reviews = generate_reviews(10, prefix="completely_random_nonsense")
    themes = assigner.assign_themes(reviews, run_id="run_1")
    
    for theme in themes:
        from app_review_insights.cluster.reconcile import UNTHEMED_LABEL
        assert theme.label in assigner.taxonomy_manager.get_combined_taxonomy() or theme.label == UNTHEMED_LABEL

def test_membership_valid(assigner):
    """Theme members should be a subset of the input reviews."""
    reviews = generate_reviews(10)
    input_ids = {r.review_id for r in reviews}
    
    themes = assigner.assign_themes(reviews, run_id="run_1")
    
    for theme in themes:
        for m_id in theme.member_review_ids:
            assert m_id in input_ids
