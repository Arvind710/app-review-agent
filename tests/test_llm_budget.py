import pytest
from unittest.mock import patch, MagicMock

from app_review_insights.storage.db import Storage
from app_review_insights.llm.budget import TokenBudgetGuard
from app_review_insights.llm.errors import GroqBudgetExceeded

@pytest.fixture
def temp_storage(tmp_path):
    db_path = tmp_path / "test_budget.db"
    return Storage(str(db_path))

def test_tpm_block_before_send(temp_storage):
    guard = TokenBudgetGuard(temp_storage)
    
    # Exceeds absolute max -> raises immediately
    with pytest.raises(GroqBudgetExceeded):
        guard.wait_if_needed(9000)

def test_pace_60s(temp_storage):
    guard = TokenBudgetGuard(temp_storage)
    
    # Back-to-back 2000-token calls: the 4th (8000) would exceed the 7000 TPM budget.
    
    with patch('time.sleep') as mock_sleep, \
         patch.object(guard, '_get_minute_bucket') as mock_minute, \
         patch.object(guard, '_get_day_bucket', return_value="2024-01-01"), \
         patch('app_review_insights.llm.budget.datetime') as mock_dt:
        
        # We need to simulate time passing when sleep is called.
        current_minute = "2024-01-01T12:00"
        mock_minute.return_value = current_minute
        
        mock_now = MagicMock()
        mock_now.second = 30
        mock_dt.now.return_value = mock_now
        
        def fake_sleep(seconds):
            # When sleep is called, the minute advances
            mock_minute.return_value = "2024-01-01T12:01"
            
        mock_sleep.side_effect = fake_sleep
        
        # First call: 2000 tokens (goes through)
        guard.wait_if_needed(2000)
        guard.record_usage(2000)
        
        # Second call: 2000 tokens (total 4000)
        guard.wait_if_needed(2000)
        guard.record_usage(2000)
        
        # Third call: 2000 tokens (total 6000)
        guard.wait_if_needed(2000)
        guard.record_usage(2000)
        
        # Fourth call: 2000 tokens (total would be 8000 > 7000). Should sleep.
        guard.wait_if_needed(2000)
        guard.record_usage(2000)
        
        assert mock_sleep.called
        
        # Verify usage in the DB for the new minute
        minute_tokens, _ = temp_storage.get_usage_since("minute_bucket", "2024-01-01T12:01")
        assert minute_tokens == 2000

def test_budget_survives_restart(temp_storage):
    guard1 = TokenBudgetGuard(temp_storage)
    
    with patch.object(guard1, '_get_minute_bucket', return_value="2024-01-01T12:00"), \
         patch.object(guard1, '_get_day_bucket', return_value="2024-01-01"):
        guard1.record_usage(4000)
        
    # Re-instantiate client (simulate restart)
    guard2 = TokenBudgetGuard(temp_storage)
    
    with patch.object(guard2, '_get_minute_bucket', return_value="2024-01-01T12:00"), \
         patch.object(guard2, '_get_day_bucket', return_value="2024-01-01"), \
         patch('time.sleep') as mock_sleep:
         
        # Attempt to use 4000 more. This would make it 8000 > 7000 limit.
        # So it should sleep.
        mock_sleep.side_effect = lambda x: None # We don't need to actually sleep in the test, just verify it tries
        
        # We need to simulate the minute changing to prevent infinite loop
        def wait_if_needed_side_effect(*args, **kwargs):
            guard2._get_minute_bucket = MagicMock(return_value="2024-01-01T12:01")
            
        mock_sleep.side_effect = wait_if_needed_side_effect
        
        guard2.wait_if_needed(4000)
        assert mock_sleep.called

def test_day_boundary_reset(temp_storage):
    guard = TokenBudgetGuard(temp_storage)
    
    with patch.object(guard, '_get_minute_bucket', return_value="2024-01-01T23:59"), \
         patch.object(guard, '_get_day_bucket', return_value="2024-01-01"):
        guard.record_usage(800)
        
    # Now it's the next day
    with patch.object(guard, '_get_minute_bucket', return_value="2024-01-02T00:00"), \
         patch.object(guard, '_get_day_bucket', return_value="2024-01-02"):
        # We can use 800 more without sleeping since it's a new minute and new day
        with patch('time.sleep') as mock_sleep:
            guard.wait_if_needed(800)
            assert not mock_sleep.called

def test_tpd_exhausted_defers(temp_storage):
    guard = TokenBudgetGuard(temp_storage)
    
    # Simulate we've used almost all the daily budget
    with patch.object(guard, '_get_day_bucket', return_value="2024-01-01"):
        guard.record_usage(179500)
        
        # Now asking for 600 more tokens should exceed 180,000 TPD
        with pytest.raises(GroqBudgetExceeded):
            guard.wait_if_needed(600)

def test_concurrent_usage_guard(tmp_path):
    # This is tested implicitly by SQLite locking, but we can verify that multiple
    # Storage instances writing to the same file update the count properly.
    db_path = tmp_path / "test_concurrent.db"
    
    storage1 = Storage(str(db_path))
    guard1 = TokenBudgetGuard(storage1)
    
    storage2 = Storage(str(db_path))
    guard2 = TokenBudgetGuard(storage2)
    
    with patch.object(guard1, '_get_minute_bucket', return_value="2024-01-01T12:00"), \
         patch.object(guard1, '_get_day_bucket', return_value="2024-01-01"), \
         patch.object(guard2, '_get_minute_bucket', return_value="2024-01-01T12:00"), \
         patch.object(guard2, '_get_day_bucket', return_value="2024-01-01"):
         
        guard1.record_usage(300)
        guard2.record_usage(400)
        
        minute_tokens, _ = storage1.get_usage_since("minute_bucket", "2024-01-01T12:00")
        assert minute_tokens == 700
