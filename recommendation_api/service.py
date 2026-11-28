"""Service layer: calls the recommendation engine and shapes its result for HTTP.

No scoring happens here; ``RecommendationEngine`` is the only implementation of the
algorithm, shared with ``scripts/run_recommendations.py``.

With a ``RecommendationCache`` (Redis, optional) a customer's results are served from the
cache until they expire or the customer subscribes or cancels (the Flask apps clear them).
"""

from __future__ import annotations

import datetime as dt

from recommendation_api.schemas import RecommendationResponse
from recommendation_engine import RecommendationEngine
from recommendation_engine.cache import RecommendationCache
from recommendation_engine.output import result_to_dict


class RecommendationService:
    def __init__(self, engine: RecommendationEngine, cache: RecommendationCache | None = None):
        self.engine = engine
        self.cache = cache

    @property
    def max_limit(self) -> int:
        return self.engine.config.limits.max_limit

    def customer_exists(self, customer_id: str) -> bool:
        repo = self.engine.repository
        return repo.customer_exists(customer_id)

    def get_recommendations(self, customer_id: str, limit: int | None = None,
                            as_of: dt.date | None = None) -> RecommendationResponse:
        variant = f"{limit or ''}:{as_of.isoformat() if as_of else ''}"
        gen = None
        if self.cache is not None:
            gen, hit = self.cache.get(customer_id, variant)
            if hit is not None:
                return RecommendationResponse.model_validate_json(hit)
        result = self.engine.generate_recommendations(customer_id=customer_id, limit=limit, as_of=as_of)
        response = RecommendationResponse.model_validate(result_to_dict(result))
        if self.cache is not None:
            self.cache.put(customer_id, gen, variant, response.model_dump_json())
        return response
