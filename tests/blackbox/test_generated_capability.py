import json
import tempfile
import unittest
from pathlib import Path

from m6eda.evidence import fingerprint
from m6eda.generated import CapabilityRegistry, CapabilityTrust
from m6eda.runtime import execute


class GeneratedCapabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / 'runtime.json'
        self.config.write_bytes(Path('config/runtime-demo.json').read_bytes())
        self.data = Path('examples/synthetic-demo.json')
        self.application = {
            'schema': {'name': 'sample', 'description': 'Return a synthetic sample',
                       'parameters': {'type': 'object', 'properties': {},
                                      'additionalProperties': False}},
            'permissions': ['synthetic.read'],
            'implementation': {'literal': 'first'},
            'source': 'source-one',
            'test': 'report-one',
            'approval': 'approval-one',
        }
        identity = fingerprint({key: self.application[key] for key in
                                ('schema', 'permissions', 'implementation')})
        self.registry = CapabilityRegistry(CapabilityTrust(
            sources={'source-one': identity}, tests={'report-one': identity},
            approvals={'approval-one': (identity, 'fixture-evaluator')},
            evaluator_id='fixture-evaluator',
        ))

    def run_selected(self, *names):
        (self.root / 'review-only.json').write_text(json.dumps({
            'schema': 'm6-policy-v1', 'allowed_tools': list(names), 'max_steps': 3,
        }), encoding='utf-8')
        return execute(self.config, self.data, 'Review synthetic sample', registry=self.registry)

    def test_each_required_item_and_legacy_use(self):
        for field in ('schema', 'permissions', 'source', 'test', 'approval'):
            with self.subTest(field=field):
                application = self.application.copy()
                del application[field]
                with self.assertRaisesRegex(ValueError, field):
                    self.registry.register(application)
                with self.assertRaisesRegex(ValueError, 'invalid capability selection'):
                    self.run_selected('sample')
                self.assertTrue(self.run_selected('audit')['result']['events'][0]['ok'])

    def test_approved_version_executes_under_task_policy(self):
        self.registry.register(self.application)
        event, = self.run_selected('sample')['result']['events']
        self.assertTrue(event['ok'])
        self.assertEqual(event['action']['tool'], 'sample')
        self.assertEqual(event['result']['value'], 'first')
        self.assertEqual(self.run_selected()['result']['events'], [])
        with self.assertRaisesRegex(ValueError, 'invalid capability selection'):
            self.run_selected('sample', 'shell')

    def test_reused_evidence_for_new_version_and_self_approval(self):
        revised = dict(self.application, implementation={'literal': 'second'})
        with self.assertRaisesRegex(ValueError, 'source'):
            self.registry.register(revised)
        with self.assertRaisesRegex(ValueError, 'approval'):
            self.registry.register(dict(self.application, approval='builder-approved'))
        with self.assertRaisesRegex(ValueError, 'permissions'):
            self.registry.register(dict(self.application, permissions=['write']))
        with self.assertRaisesRegex(ValueError, 'invalid capability selection'):
            self.run_selected('sample')

    def test_configuration_cannot_provision_its_own_registry(self):
        self.registry.register(self.application)
        self.run_selected('sample')
        with self.assertRaisesRegex(ValueError, 'invalid capability selection'):
            execute(self.config, self.data, 'Review synthetic sample')

    def test_rejected_replacement_keeps_the_approved_version(self):
        identity = self.registry.register(self.application)
        revised = dict(self.application, implementation={'literal': 'second'})
        with self.assertRaisesRegex(ValueError, 'source'):
            self.registry.register(revised)
        event, = self.run_selected('sample')['result']['events']
        self.assertEqual(event['result'], {'value': 'first', 'capability_sha256': identity})


if __name__ == '__main__':
    unittest.main()
