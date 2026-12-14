"""Validate stored Recommendation selections against their original candidate pool."""

from travel_agent.poi_identity import poi_identity

from typing import Literal

from pydantic import AliasChoices, Field, model_validator

try:
    from ..orchestrator.orchestrator import StrictModel
except ImportError:
    from orchestrator.orchestrator import StrictModel


class Assessment(StrictModel):
    poi_id: str = Field(min_length=1, alias="_id", validation_alias=AliasChoices("_id", "poi_id", "fsq_place_id"))
    decision: Literal['eligible', 'exclude', 'uncertain']
    reason: str = Field(min_length=1, max_length=2000)
    limitations: list[str] = Field(max_length=20)


class Selection(StrictModel):
    selected_ids: list[str] = Field(max_length=50)
    assessments: list[Assessment] = Field(max_length=100)
    limitations: list[str] = Field(max_length=20)

    @model_validator(mode='after')
    def consistent(self):
        ids = [assessment.poi_id for assessment in self.assessments]
        if len(set(ids)) != len(ids) or len(set(self.selected_ids)) != len(self.selected_ids):
            raise ValueError('Duplicate selected/assessed ID')
        eligible = {assessment.poi_id for assessment in self.assessments if assessment.decision == 'eligible'}
        if not set(self.selected_ids) <= eligible:
            raise ValueError('Selected POI must have an eligible assessment')
        return self


def validate_selection(raw, candidates, requested_count):
    """Check candidate coverage, selection size and eligibility before composing."""
    result = Selection.model_validate(raw.model_dump(by_alias=True) if isinstance(raw, Selection) else raw)
    candidate_ids = {poi_identity(candidate['poi']) for candidate in candidates}
    if len(result.selected_ids) > requested_count:
        raise ValueError('Too many selected POIs')
    if {assessment.poi_id for assessment in result.assessments} != candidate_ids:
        raise ValueError('Agent must assess precisely the provided candidates')
    if any(not assessment.reason.strip() for assessment in result.assessments):
        raise ValueError('Blank assessment reason')
    return result
