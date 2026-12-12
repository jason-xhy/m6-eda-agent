import unittest
from copy import deepcopy

from m6eda.agent import run
from m6eda.evidence import fingerprint
from m6eda.generated import CapabilityRegistry, CapabilityTrust


class GeneratedCapabilityTrustTests(unittest.TestCase):
    def setUp(self):
        self.application = {
            'schema': {'name': 'sample', 'description': 'Synthetic sample',
                       'parameters': {'type': 'object', 'properties': {},
                                      'additionalProperties': False}},
            'permissions': ['synthetic.read'], 'implementation': {'literal': 'a'},
            'source': 'source', 'test': 'test', 'approval': 'approval',
        }

    def identity(self, application):
        return fingerprint({field: application[field] for field in
                            ('schema', 'permissions', 'implementation')})

    def trust(self, source, test, approval, evaluator='independent'):
        return CapabilityTrust({'source': source}, {'test': test},
                               {'approval': (approval, evaluator)}, 'independent')

    def test_stale_test_and_wrong_evaluator_cannot_authorize_revised_bytes(self):
        original = self.identity(self.application)
        revised = dict(self.application, implementation={'literal': 'b'})
        candidate = self.identity(revised)
        for reason, trust in (
            ('test', self.trust(candidate, original, candidate)),
            ('approval', self.trust(candidate, candidate, original)),
            ('approval', self.trust(candidate, candidate, candidate, 'builder')),
        ):
            with self.subTest(reason=reason, trust=trust):
                registry = CapabilityRegistry(trust)
                with self.assertRaisesRegex(ValueError, reason):
                    registry.register(revised)
                self.assertEqual(registry.snapshot(), {})
        registry = CapabilityRegistry(self.trust(candidate, candidate, candidate))
        self.assertEqual(registry.register(revised), candidate)
        self.assertEqual(registry.snapshot()['sample'].invoke({})['value'], 'b')

    def test_published_snapshot_cannot_change_admitted_bytes_or_grant_permission(self):
        identity = self.identity(self.application)
        trust = self.trust(identity, identity, identity)
        registry = CapabilityRegistry(trust)
        registry.register(self.application)
        trust.sources.clear()
        self.application['implementation']['literal'] = 'modified'
        snapshot = registry.snapshot()
        snapshot['sample'].schema()['parameters']['properties']['injected'] = {}
        entry = registry.snapshot()['sample']
        self.assertEqual(entry.invoke({})['value'], 'a')
        self.assertEqual(entry.schema()['parameters']['properties'], {})
        with self.assertRaisesRegex(ValueError, 'empty arguments'):
            entry.invoke({'extra': 'value'})

        def provider(task, tools, events):
            self.assertEqual(tools, [])
            return {'tool': 'sample', 'arguments': {}}

        result = run({'schematic': [], 'pcb': []}, 'sample', provider, policy={
            'schema': 'm6-policy-v1', 'allowed_tools': [], 'max_steps': 1,
        }, generated=snapshot)
        event, = result['events']
        self.assertFalse(event['ok'])
        self.assertEqual(event['error'], 'tool denied by policy')

    def test_builtin_name_and_invalid_schema_are_rejected(self):
        identity = self.identity(self.application)
        registry = CapabilityRegistry(self.trust(identity, identity, identity))
        for name, allow_extra in (('audit', False), ('sample', True), ('sample', 0)):
            with self.subTest(name=name, allow_extra=allow_extra):
                malformed = deepcopy(self.application)
                malformed['schema']['name'] = name
                malformed['schema']['parameters']['additionalProperties'] = allow_extra
                with self.assertRaisesRegex(ValueError, 'schema'):
                    registry.register(malformed)
        self.assertEqual(registry.snapshot(), {})
