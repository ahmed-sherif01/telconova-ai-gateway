"""The model garden register: approved models, their data clearance, prices and alias routes.

Loaded once at startup. Any problem raises `RegisterError`, so the gateway refuses to start rather
than route with a register it cannot trust.
"""

import datetime as dt
from enum import IntEnum
from pathlib import Path
from typing import Annotated, Any, Self

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_serializer,
    model_validator,
)

from common.schemas import Alias, Tier


class Classification(IntEnum):
    """Data classification of a request, and the most a model may receive. Ordered."""

    PUBLIC = 1
    INTERNAL = 2
    CUSTOMER = 3

    @classmethod
    def parse(cls, value: Any) -> "Classification":
        if isinstance(value, cls):
            return value
        if isinstance(value, str) and value.upper() in cls.__members__:
            return cls[value.upper()]
        raise ValueError(f"classification must be one of {[c.name.lower() for c in cls]}")

    @property
    def label(self) -> str:
        return self.name.lower()


class RegisterError(RuntimeError):
    """The register is missing or breaks a rule. The gateway must not start."""


Price = Annotated[float, Field(ge=0)]


class ModelEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    tier: Tier
    upstream: str = Field(min_length=1)
    served_model: str = Field(min_length=1)
    max_classification: Classification
    cost_per_1k_input: Price
    cost_per_1k_output: Price
    owner: str = Field(min_length=1)
    approved: dt.date

    @model_validator(mode="before")
    @classmethod
    def _parse_classification(cls, data: Any) -> Any:
        if isinstance(data, dict) and "max_classification" in data:
            data = {**data, "max_classification": Classification.parse(data["max_classification"])}
        return data

    @field_serializer("max_classification")
    def _dump_classification(self, value: Classification) -> str:
        return value.label

    @model_validator(mode="after")
    def _external_never_customer(self) -> Self:
        if self.tier is Tier.EXTERNAL and self.max_classification >= Classification.CUSTOMER:
            raise ValueError(f"{self.name}: an external model may not be cleared for customer data")
        return self

    def clears(self, level: Classification) -> bool:
        return self.max_classification >= level

    def cost_eur(self, prompt_tokens: int, completion_tokens: int) -> float:
        return (
            prompt_tokens * self.cost_per_1k_input + completion_tokens * self.cost_per_1k_output
        ) / 1000


class ModelRegister(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int = Field(ge=1)
    currency: str = Field(min_length=3, max_length=3)
    models: list[ModelEntry] = Field(min_length=1)
    routes: dict[str, list[str]]

    @model_validator(mode="after")
    def _check_routes(self) -> Self:
        names = [m.name for m in self.models]
        if len(names) != len(set(names)):
            raise ValueError("model names must be unique")
        by_name = {m.name: m for m in self.models}
        aliases = {a.value for a in Alias}
        if missing := aliases - self.routes.keys():
            raise ValueError(f"no route for alias {sorted(missing)}")
        if unknown := self.routes.keys() - aliases:
            raise ValueError(f"route for unknown alias {sorted(unknown)}")
        for alias, route in self.routes.items():
            if not route:
                raise ValueError(f"{alias}: route is empty")
            if not_listed := [n for n in route if n not in by_name]:
                raise ValueError(f"{alias}: route names unlisted models {not_listed}")
            if len(route) != len(set(route)):
                raise ValueError(f"{alias}: route lists a model twice")
            if not by_name[route[-1]].clears(Classification.CUSTOMER):
                raise ValueError(f"{alias}: route must end in a model cleared for customer data")
        return self

    def model(self, name: str) -> ModelEntry:
        return next(m for m in self.models if m.name == name)

    def route(self, alias: str) -> list[ModelEntry]:
        """Models for an alias, in order of preference. Unknown aliases get the strictest route."""
        names = self.routes.get(alias)
        if names is None:
            return [self.model(self.routes[Alias.TELCO_CHAT.value][-1])]
        return [self.model(n) for n in names]


def load_register(path: str | Path) -> ModelRegister:
    file = Path(path)
    try:
        raw = yaml.safe_load(file.read_text())
    except FileNotFoundError as exc:
        raise RegisterError(f"model register not found at {file}") from exc
    except yaml.YAMLError as exc:
        raise RegisterError(f"model register at {file} is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise RegisterError(f"model register at {file} must be a mapping")
    try:
        return ModelRegister.model_validate(raw)
    except ValidationError as exc:
        raise RegisterError(f"model register at {file} is invalid: {exc}") from exc
