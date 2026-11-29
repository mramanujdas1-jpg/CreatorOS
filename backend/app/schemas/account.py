from typing import Literal

from pydantic import BaseModel, Field, field_validator


class OnboardIn(BaseModel):
    name: str = Field(max_length=100)
    role: Literal["creator", "seller"]  # nobody can choose any other role

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name is required")
        return value


class UserOut(BaseModel):
    id: int
    name: str
    role: str
    model_config = {"from_attributes": True}
