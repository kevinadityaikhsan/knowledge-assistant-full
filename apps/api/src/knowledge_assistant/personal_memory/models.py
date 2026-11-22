"""Request bodies of the saved-memory routes."""

from pydantic import BaseModel, Field, field_validator


class MemoryBody(BaseModel):
    text: str = Field(min_length=1, max_length=500)

    # The limits apply to the text as it is saved, without surrounding spaces.
    @field_validator("text", mode="before")
    @classmethod
    def stripped(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class MemorySettings(BaseModel):
    enabled: bool
