"""Local registration of declarative synthetic capabilities.

The trusted host supplies verified evidence records. An application supplies
only their references. Neither a policy file nor a model supplies trusted records.
"""

from copy import deepcopy
from dataclasses import dataclass
from threading import Lock
from typing import Mapping

from m6eda.capabilities import TOOLS
from m6eda.evidence import fingerprint


@dataclass(frozen=True)
class CapabilityTrust:
    sources: Mapping[str, str]
    tests: Mapping[str, str]
    approvals: Mapping[str, tuple[str, str]]
    evaluator_id: str


@dataclass(frozen=True)
class RegisteredCapability:
    name: str
    description: str
    value: str
    identity: str

    def schema(self):
        return {
            'name': self.name,
            'description': self.description,
            'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False},
        }

    def invoke(self, args):
        if not isinstance(args, dict) or args:
            raise ValueError('synthetic capability requires an empty arguments object')
        return {'value': self.value, 'capability_sha256': self.identity}


class CapabilityRegistry:
    """Session-local registry owned by the trusted synthetic runtime host."""

    def __init__(self, trust: CapabilityTrust):
        if not isinstance(trust.evaluator_id, str) or not trust.evaluator_id.strip():
            raise ValueError('trusted evaluator identity required')
        self._trust = CapabilityTrust(dict(trust.sources), dict(trust.tests),
                                      dict(trust.approvals), trust.evaluator_id)
        self._entries = {}
        self._lock = Lock()

    def register(self, application):
        application = deepcopy(application)
        fields = ('schema', 'permissions', 'implementation', 'source', 'test', 'approval')
        if not isinstance(application, dict):
            raise ValueError('capability application must be an object')
        for field in fields:
            if field not in application:
                raise ValueError(f'capability {field} required')
        if set(application) != set(fields):
            raise ValueError('unknown capability application fields')

        schema = application['schema']
        if not isinstance(schema, dict) or set(schema) != {'name', 'description', 'parameters'}:
            raise ValueError('invalid capability schema')
        name, description, params = schema['name'], schema['description'], schema['parameters']
        if (not isinstance(name, str) or not name.isidentifier() or not name.isascii()
                or any(tool['name'] == name for tool in TOOLS)
                or not isinstance(description, str) or not description.strip()
                or not isinstance(params, dict)
                or set(params) != {'type', 'properties', 'additionalProperties'}
                or params['type'] != 'object' or params['properties'] != {}
                or params['additionalProperties'] is not False):
            raise ValueError('invalid capability schema')
        if application['permissions'] != ['synthetic.read']:
            raise ValueError('capability permissions exceed the synthetic runtime scope')
        implementation = application['implementation']
        if (not isinstance(implementation, dict) or set(implementation) != {'literal'}
                or not isinstance(implementation['literal'], str)):
            raise ValueError('unsupported synthetic capability implementation')

        identity = fingerprint({field: application[field] for field in fields[:3]})
        evidence = {
            'source': (self._trust.sources, identity),
            'test': (self._trust.tests, identity),
            'approval': (self._trust.approvals, (identity, self._trust.evaluator_id)),
        }
        for field, (verified, expected) in evidence.items():
            reference = application[field]
            if not isinstance(reference, str) or not reference or verified.get(reference) != expected:
                raise ValueError(f'unverified capability {field} for this version')

        entry = RegisteredCapability(name, description, implementation['literal'], identity)
        with self._lock:
            existing = self._entries.get(name)
            if existing is not None and existing != entry:
                raise ValueError('capability name already bound in this runtime')
            self._entries[name] = entry
        return identity

    def snapshot(self):
        with self._lock:
            return self._entries.copy()
