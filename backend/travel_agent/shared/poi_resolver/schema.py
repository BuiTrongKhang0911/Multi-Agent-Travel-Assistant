from pydantic import AliasChoices, ConfigDict, Field, field_validator

from travel_agent.orchestrator.orchestrator import StrictModel
from travel_agent.shared.administrative_boundaries.registry import registry


class PlaceTarget(StrictModel):
    model_config = ConfigDict(frozen=True)
    name: str = Field(min_length=1, max_length=300)
    address_hint: str | None = Field(default=None, max_length=300,
                                     validation_alias=AliasChoices('address_hint', 'location_hint'))
    ward: str | None = Field(default=None, max_length=200)
    district: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=200)

    @field_validator('*', mode='before')
    @classmethod
    def strip_whitespace(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value

    def label(self):
        return ', '.join(value for value in self.model_dump().values() if value)

    def zones(self):
        for level in ('district', 'ward', 'city'):
            label = getattr(self, level)
            if label:
                hits = registry().resolve(label, level)
                yield [f['properties']['area_id'] for f in hits]
