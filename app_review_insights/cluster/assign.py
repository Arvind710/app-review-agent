import logging
import uuid
import numpy as np
from typing import List, Dict
from sklearn.cluster import KMeans
from sklearn.metrics.pairwise import cosine_similarity

from app_review_insights.storage.models import ReviewRecord, ThemeRecord
from app_review_insights.config import Settings
from app_review_insights.cluster.embed import get_embedder
from app_review_insights.cluster.taxonomy import TaxonomyManager
from app_review_insights.cluster.reconcile import propose_label, classify_reviews, UNTHEMED_LABEL

logger = logging.getLogger(__name__)

class ClusterAssigner:
    def __init__(self, config: Settings, taxonomy_manager: TaxonomyManager, groq_client=None, label_store=None):
        self.config = config
        # Storage with get_review_labels/save_review_labels: reuse earlier LLM labels
        self.label_store = label_store
        self.taxonomy_manager = taxonomy_manager
        self.embedder = get_embedder()
        self.groq_client = groq_client

    def assign_themes(
        self,
        reviews: List[ReviewRecord],
        run_id: str,
        prior_labels: List[str] = None
    ) -> List[ThemeRecord]:
        """
        Theme assignment in two passes:

        1. Per-review matching — each review is compared individually against
           keyword-enriched taxonomy prototypes and joins the label it actually
           matches. (Labelling whole KMeans clusters by centroid put every member
           of a large mixed cluster under one label regardless of content.)
        2. LLM classification — residual reviews (short/Hinglish/vague, weak
           TF-IDF signal) are classified individually by the LLM when a client
           is available.
        3. Residual clustering — anything still unmatched is KMeans-clustered
           to discover novel themes, labelled by centroid similarity or LLM
           reconciliation; clusters with no defensible label become UNTHEMED_LABEL.

        Real themes are capped at theme_cap (members of dropped labels are
        reassigned to the closest kept theme); the Unthemed bucket sits outside
        the cap — it is coverage bookkeeping, not a theme.
        """
        if not reviews:
            return []

        # 1. Prepare data
        texts = [r.title + " " + r.text if r.title else r.text for r in reviews]
        review_ids = [r.review_id for r in reviews]

        # 2. Embed reviews (TF-IDF space is fit on this batch)
        self.embedder.reset()
        review_embeddings = np.array(self.embedder.embed(texts))

        # 3. Embed taxonomy prototypes: label text enriched with domain keywords
        taxonomy = self.taxonomy_manager.get_combined_taxonomy(prior_labels)
        keywords = self.config.taxonomy_keywords
        for label in keywords:
            if label not in taxonomy:
                taxonomy.append(label)
        prototypes = [f"{label} {keywords.get(label, '')}".strip() for label in taxonomy]
        taxonomy_embeddings = np.array(self.embedder.embed(prototypes))

        # 4. Pass 1 — per-review assignment
        sims = cosine_similarity(review_embeddings, taxonomy_embeddings)
        label_groups: Dict[str, List[int]] = {}
        unmatched: List[int] = []
        for idx in range(len(reviews)):
            best = int(np.argmax(sims[idx]))
            if sims[idx][best] >= self.config.review_assign_threshold:
                label_groups.setdefault(taxonomy[best], []).append(idx)
            else:
                unmatched.append(idx)
        logger.info(
            "Per-review assignment: %d matched across %d labels, %d residual",
            len(reviews) - len(unmatched), len(label_groups), len(unmatched),
        )

        # 5. Pass 2 — LLM classification of the residue, one review at a time.
        # Reviews the LLM explicitly judges Unthemed skip novel-theme discovery:
        # each was already assessed individually, so clustering them again just
        # burns LLM budget proposing labels for content-free text.
        llm_unthemed: List[int] = []
        if unmatched and self.groq_client:
            allowed = taxonomy + [UNTHEMED_LABEL]
            # Reviews the LLM labelled in an earlier run keep that label (if it is
            # still an allowed theme); only new ones cost tokens.
            model = getattr(self.groq_client, "model", "")
            cached = (self.label_store.get_review_labels([review_ids[i] for i in unmatched], model)
                      if self.label_store else {})
            classified = {idx: cached[review_ids[idx]] for idx in unmatched
                          if cached.get(review_ids[idx]) in allowed}
            def _save(batch):
                if self.label_store and batch:
                    self.label_store.save_review_labels({review_ids[i]: lab for i, lab in batch.items()}, model)
            fresh = classify_reviews(
                {idx: texts[idx] for idx in unmatched if idx not in classified},
                allowed,
                self.groq_client,
                on_batch=_save,
            )
            classified.update(fresh)
            logger.info("LLM labels: %d reused, %d new", len(classified) - len(fresh), len(fresh))
            still_unmatched = []
            for idx in unmatched:
                label = classified.get(idx)
                if label and label != UNTHEMED_LABEL:
                    label_groups.setdefault(label, []).append(idx)
                elif label == UNTHEMED_LABEL:
                    llm_unthemed.append(idx)
                else:
                    still_unmatched.append(idx)
            unmatched = still_unmatched

        # 6. Pass 3 — cluster what's left to discover novel themes
        if unmatched:
            k = min(self.config.theme_cap, len(unmatched))
            kmeans = KMeans(n_clusters=k, random_state=42, n_init="auto")
            cluster_labels = kmeans.fit_predict(review_embeddings[unmatched])

            clusters: Dict[int, List[int]] = {i: [] for i in range(k)}
            for pos, cluster_id in enumerate(cluster_labels):
                clusters[cluster_id].append(unmatched[pos])

            for cluster_id in sorted(clusters):
                member_indices = clusters[cluster_id]
                if not member_indices:
                    continue
                centroid = np.mean(review_embeddings[member_indices], axis=0).reshape(1, -1)
                csims = cosine_similarity(centroid, taxonomy_embeddings)[0]
                max_sim_idx = int(np.argmax(csims))
                if csims[max_sim_idx] >= self.config.theme_reconcile_threshold:
                    label = taxonomy[max_sim_idx]
                else:
                    sample_texts = [texts[idx] for idx in member_indices[:5]]
                    label = propose_label(sample_texts, taxonomy, self.groq_client)
                    if not label:
                        label = UNTHEMED_LABEL
                label_groups.setdefault(label, []).extend(member_indices)

        if llm_unthemed:
            label_groups.setdefault(UNTHEMED_LABEL, []).extend(llm_unthemed)

        # 7. Cap enforcement: keep the largest theme_cap labels, reassign the rest
        # to the closest kept theme (by similarity to the kept theme's member
        # centroid). The Unthemed bucket sits outside the cap.
        unthemed_members = label_groups.pop(UNTHEMED_LABEL, None)
        if len(label_groups) > self.config.theme_cap:
            ordered = sorted(label_groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
            kept = ordered[: self.config.theme_cap]
            dropped = ordered[self.config.theme_cap:]
            logger.info(
                "Theme cap: keeping %s, reassigning %d reviews from %s",
                [lbl for lbl, _ in kept], sum(len(m) for _, m in dropped), [lbl for lbl, _ in dropped],
            )
            kept_centroids = np.vstack(
                [np.mean(review_embeddings[members], axis=0) for _, members in kept]
            )
            label_groups = dict(kept)
            for _, members in dropped:
                move_sims = cosine_similarity(review_embeddings[members], kept_centroids)
                for pos, idx in enumerate(members):
                    target_label = kept[int(np.argmax(move_sims[pos]))][0]
                    label_groups[target_label].append(idx)
        if unthemed_members:
            label_groups[UNTHEMED_LABEL] = unthemed_members

        themes = []
        for label, merged_indices in label_groups.items():
            theme = ThemeRecord(
                theme_id=str(uuid.uuid4()),
                run_id=run_id,
                label=label,
                member_count=len(merged_indices),
                member_review_ids=[review_ids[idx] for idx in merged_indices]
            )
            themes.append(theme)

        return themes
