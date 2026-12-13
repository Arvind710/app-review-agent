from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, model_validator
from typing import Dict, Literal, Optional, List
import yaml
import os

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Product identifiers
    app_id: str = Field(..., description="App Store app ID")
    storefronts: List[str] = Field(default_factory=lambda: ["us"], description="App Store storefronts")
    play_package_name: Optional[str] = Field(None, description="Play package name")
    play_max_pages: int = Field(5, ge=1, le=100, description="Play Store pages (up to 1,000 reviews each) to read per run; raise it to backfill past weeks")
    play_export_path: Optional[str] = Field(None, description="Play Store CSV export path")
    
    # Window
    window_weeks: int = Field(12, ge=8, le=12, description="Window size (default 12wk, min 8wk)")
    low_signal_threshold: int = Field(50, description="Minimum review volume to not be flagged as low signal")
    
    # Clustering
    theme_cap: int = Field(5, description="Theme cap (5)")
    seed_taxonomy: List[str] = Field(
        default_factory=lambda: ["Account Onboarding Issues", "KYC Verification", "Payment Processing Failures", "Account Statements", "Withdrawal Delays"],
        description="Seed taxonomy for theme clustering"
    )
    theme_reconcile_threshold: float = Field(0.3, description="Similarity threshold for theme reconciliation")
    complaint_max_rating: int = Field(3, ge=1, le=5, description="Reviews at or below this rating count as complaints when ranking the pulse's top themes")
    non_actionable_themes: List[str] = Field(
        default_factory=lambda: ["Overall Satisfaction"],
        description="Sentiment-only themes that name no product area; never ranked into the pulse's top 3",
    )
    review_assign_threshold: float = Field(
        0.05,
        description="Minimum per-review similarity to a taxonomy prototype for direct assignment; below it the review goes to residual clustering",
    )
    taxonomy_keywords: Dict[str, str] = Field(
        default_factory=lambda: {
            "Trading Features": (
                "trading trade order orders intraday option options futures fno chart charts candle "
                "stoploss stop loss target buy sell sold execution executed pending gtt limit market "
                "price watchlist ipo stock stocks share shares margin leverage exit position square"
            ),
            "Investment Experience": (
                "invest investment investing sip sips mutual fund funds portfolio returns profit "
                "gold bonds etf fd long term wealth dividend savings"
            ),
            "Fees And Charges": (
                "fee fees charge charges charged brokerage commission hidden dp amc tax deducted "
                "deduction expensive costly cheap free pricing"
            ),
            "Customer Support": (
                "support customer care service executive response reply helpline ticket query "
                "complaint resolve resolution contact call email chat helpdesk"
            ),
            "App Performance": (
                "lag lagging slow crash crashes hang freeze frozen stuck loading load glitch bug "
                "bugs error errors technical server down not working open update issue problem"
            ),
            "User Experience": (
                "ui ux interface design layout easy simple clean smooth user friendly navigation "
                "beautiful look feel intuitive convenient dark mode language hindi telugu tamil"
            ),
            "Payments & Withdrawals": (
                "withdraw withdrawal deposit payment payments refund bank upi money amount balance "
                "transfer credited debited failed transaction wallet fraud scam paisa paise"
            ),
            "KYC & Onboarding": (
                "kyc verification verify account opening open document documents pan aadhaar aadhar "
                "signup sign register registration activation onboarding demat"
            ),
            "Overall Satisfaction": (
                "good nice best excellent awesome amazing great love superb wonderful worst bad poor "
                "useless waste happy satisfied thanks thank recommend bekar bakwas ghatiya accha"
            ),
        },
        description="Keyword prototypes per theme label, used for per-review theme matching",
    )
    
    # LLM
    llm_provider: Literal["anthropic", "groq"] = Field("anthropic", description="Which LLM API every step uses")
    anthropic_model_name: str = Field("claude-sonnet-5-5", description="Claude model")
    anthropic_api_key: Optional[str] = Field(
        None, description="Optional; without it the SDK uses ANTHROPIC_API_KEY or an `ant auth login` profile")
    groq_api_key: Optional[str] = Field(None, description="Groq API key (needed when llm_provider is groq)")
    groq_model_name: str = Field("openai/gpt-oss-120b", description="Groq model name")
    
    @model_validator(mode="after")
    def _provider_key(self):
        if self.llm_provider == "groq" and not self.groq_api_key:
            raise ValueError("groq_api_key is required when llm_provider is groq")
        return self

    # MCP
    mcp_api_key: str = Field(..., description="API Key to authenticate with the MCP Server")
    docs_mcp_endpoint: Optional[str] = None
    gmail_mcp_endpoint: Optional[str] = None
    google_doc_id: Optional[str] = None
    dashboard_url: Optional[str] = Field(
        "https://groww-app-review-analyst-agent.streamlit.app",
        description="Public dashboard; linked from each week's Doc entry and email (opens that week)",
    )
    
    # Delivery
    recipient_email: str = Field(..., description="Recipient email")
    
    # Filters
    min_word_count: int = Field(8, description="Minimum word count")
    filter_emoji: bool = Field(True, description="Filter reviews with emoji")
    filter_hindi: bool = Field(True, description="Filter Hindi language reviews")

def load_config() -> Settings:
    # We can also load from config.yaml if it exists
    config_kwargs = {}
    if os.path.exists("config.yaml"):
        with open("config.yaml", "r") as f:
            yaml_config = yaml.safe_load(f)
            if yaml_config:
                config_kwargs.update(yaml_config)
    
    return Settings(**config_kwargs)
