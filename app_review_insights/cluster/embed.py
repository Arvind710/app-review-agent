import logging
from typing import List, Protocol
from sklearn.feature_extraction.text import TfidfVectorizer

logger = logging.getLogger(__name__)

class ReviewEmbedder(Protocol):
    def embed(self, texts: List[str]) -> List[List[float]]:
        """Embed a list of text strings into a list of vectors."""
        ...

class LocalTfIdfEmbedder:
    """
    A lightweight, local embedder using TF-IDF. 
    It doesn't hit any external API, thus saving Groq budget and avoiding external dependencies.
    """
    def __init__(self, max_features: int = 1000):
        self.vectorizer = TfidfVectorizer(
            stop_words='english',
            max_features=max_features,
            strip_accents='unicode'
        )
        self._is_fitted = False

    def embed(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        
        # Fit vectorizer if not already fitted, or just transform
        # For a completely novel batch, we typically want to fit_transform
        # To make it deterministic for clustering this batch, we fit_transform on the input texts.
        # Note: If we need to embed new texts (e.g. taxonomy) into the same space, 
        # we'd need to ensure the vectorizer is already fitted on the reviews corpus.
        
        if not self._is_fitted:
            vectors = self.vectorizer.fit_transform(texts)
            self._is_fitted = True
        else:
            vectors = self.vectorizer.transform(texts)
            
        return vectors.toarray().tolist()
    
    def reset(self):
        """Reset the vectorizer state so it can be fitted on a new batch."""
        self._is_fitted = False
        self.vectorizer = TfidfVectorizer(
            stop_words='english',
            max_features=self.vectorizer.max_features,
            strip_accents='unicode'
        )

def get_embedder() -> ReviewEmbedder:
    """Factory to return the configured embedder."""
    return LocalTfIdfEmbedder()
