"""Explicit capability registration; no dynamic imports or runtime code loading."""
from __future__ import annotations

from typing import Any, Mapping, Protocol, runtime_checkable

from factory_core.contracts import CapabilitySpec, ExecutionContext


@runtime_checkable
class Capability(Protocol):
    @property
    def spec(self) -> CapabilitySpec: ...

    def validate_arguments(self, arguments: Mapping[str, Any]) -> None: ...

    def execute(self, arguments: Mapping[str, Any], context: ExecutionContext) -> Mapping[str, Any]: ...


class CapabilityRegistry:
    """Registry populated only with capability objects explicitly constructed by trusted code."""

    def __init__(self) -> None:
        self._items: dict[str, Capability] = {}

    def register(self, capability: Capability) -> None:
        if not isinstance(capability, Capability):
            raise TypeError("capability must implement the Factory Capability protocol")
        name = capability.spec.name
        if name in self._items:
            raise ValueError("capability already registered")
        self._items[name] = capability

    def resolve(self, name: str) -> Capability:
        try:
            return self._items[name]
        except KeyError as exc:
            raise KeyError("capability not registered") from exc

    def describe(self) -> tuple[CapabilitySpec, ...]:
        return tuple(self._items[name].spec for name in sorted(self._items))

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._items))
