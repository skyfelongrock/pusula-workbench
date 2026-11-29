import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from pusula.io import digest
from pusula.verify import (candidate_fingerprint, receipt_is_current, validate_config,
                           verify_candidate, parse_xcode_results)


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.project = self.base / 'source'
        self.tests = self.project / 'tests'
        self.tests.mkdir(parents=True)
        self.config = {'kind': 'unittest', 'expected_tests': ['test_domain.Domain.test_rule']}
        self.bindings = {'spec_hash': digest(1), 'policy_hash': digest(2), 'verification_hash': digest(self.config)}
        self.set_test('self.assertEqual(2 + 2, 4)')
        for argv in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c', 'user.email=test@local.invalid',
                                                        'commit', '-qm', 'baseline']):
            subprocess.run(['git', *argv], cwd=self.project, check=True)

    def set_test(self, body):
        (self.tests / 'test_domain.py').write_text('import unittest\nfrom pathlib import Path\n'
            'class Domain(unittest.TestCase):\n    def test_rule(self):\n        ' + body + '\n')

    def run_test(self, output='evidence'):
        return verify_candidate(self.project, self.config, self.base / output, bindings=self.bindings)

    def test_real_pass_and_invalidations(self):
        receipt = self.run_test()
        self.assertEqual(receipt['status'], 'passed', receipt)
        self.assertEqual(receipt['test_ids'], self.config['expected_tests'])
        self.assertTrue(receipt_is_current(receipt, self.project, self.bindings))
        for name in self.bindings:
            self.assertFalse(receipt_is_current(receipt, self.project, {**self.bindings, name: digest(3)}))
        (self.project / 'untracked.input').write_text('changed')
        self.assertFalse(receipt_is_current(receipt, self.project, self.bindings))
        (self.project / 'untracked.input').unlink()
        self.assertFalse(receipt_is_current({**receipt, 'artifacts': []}, self.project, self.bindings))
        self.assertFalse(receipt_is_current({**receipt, 'tests_run': 0}, self.project, self.bindings))
        Path(receipt['artifacts'][0]['path']).write_bytes(b'broken')
        self.assertFalse(receipt_is_current(receipt, self.project, self.bindings))

    def test_real_fail_skip_missing_zero_and_expected_failure(self):
        for i, body in enumerate(['self.fail("bug")', 'self.skipTest("platform")', 'self.assertTrue(True)']):
            with self.subTest(body=body):
                self.set_test(body)
                if i == 2:
                    self.config['expected_tests'].append('test_domain.Domain.test_rule_missing')
                self.bindings['verification_hash'] = digest(self.config)
                self.assertEqual(self.run_test(str(i))['status'], 'failed')
        (self.tests / 'test_domain.py').unlink()
        self.assertEqual(self.run_test('zero')['status'], 'failed')
        self.set_test('self.fail("expected")')
        src = self.tests / 'test_domain.py'
        src.write_text(src.read_text().replace('    def test_', '    @unittest.expectedFailure\n    def test_'))
        self.config['expected_tests'].pop()
        self.bindings['verification_hash'] = digest(self.config)
        self.assertEqual(self.run_test('expected')['status'], 'failed')

    def test_mutating_test(self):
        self.set_test("Path('changed').touch()")
        receipt = self.run_test()
        self.assertNotEqual(receipt['status'], 'passed')
        self.assertNotEqual(receipt['fingerprint_before'], receipt['fingerprint_after'])

    def test_abnormal_exit_and_timeout_block(self):
        for i, body in enumerate(['__import__("os")._exit(0)', '__import__("time").sleep(5)']):
            self.set_test(body)
            self.config['timeout_seconds'] = 1
            self.bindings['verification_hash'] = digest(self.config)
            self.assertEqual(self.run_test(str(i))['status'], 'blocked')

    def test_path_boundaries(self):
        with self.assertRaises(ValueError):
            verify_candidate(self.project, self.config, self.project / 'evidence')
        (self.project / 'link').symlink_to(self.base)
        with self.assertRaises(ValueError):
            candidate_fingerprint(self.project)

    def test_config_rejects_arbitrary_execution_and_nested_globs(self):
        for change in [{'command':['echo','PASS']}, {'kind':'shell'}, {'start_dir':'../'}, {'pattern':'../test*'},
                       {'expected_tests':[]}, {'timeout_seconds':True}]:
            self.assertTrue(validate_config({**self.config, **change}))

    def test_subtest_failure_is_visible(self):
        self.set_test('with self.subTest(x=2):\n            self.assertEqual(2, 1)')
        self.assertEqual(self.run_test()['status'], 'failed')

    def test_missing_git_blocks_before_xcode(self):
        conf = {'kind':'xcode', 'protected_paths':['AppTests','Local.xctestplan'], 'project':'App.xcodeproj', 'scheme':'App', 'test_plan':'ReleaseTests',
                'destinations':['platform=iOS Simulator,id=11111111-1111-1111-1111-111111111111'],
                'expected_test_ids':['AppTests/testRule()']}
        (self.project / 'App.xcodeproj').mkdir()
        with patch.dict(os.environ, {'PATH':''}):
            receipt = verify_candidate(self.project, conf, self.base / 'apple')
        self.assertEqual(receipt['status'], 'blocked')

    def test_xcode_protocol_fixture_strict_counts_status_and_identity(self):
        summary = dict(totalTestCount=1, passedTests=1, failedTests=0, skippedTests=0, expectedFailures=0,
                       result='Passed')
        nodes = {'testNodes':[{'nodeType':'Unit test bundle','result':'Passed','children':[
                    {'nodeType':'Test Case','nodeIdentifier':'Suite/testA()', 'result':'Passed'}]}]}
        self.assertEqual(parse_xcode_results(summary, nodes, ['Suite/testA()']), ['Suite/testA()'])
        aliased = {'testNodes':[{'nodeType':'Test Case', 'nodeIdentifier':'Suite/testA()',
                                 'nodeIdentifierURL':'test://local/Suite/testA()', 'result':'Passed'}]}
        self.assertEqual(parse_xcode_results(summary, aliased, ['Suite/testA()']), ['Suite/testA()'])
        for delta, detail, required in [({'skippedTests':1},nodes,['Suite/testA()']), ({},nodes,['testA']),
                ({'passedTests':True},nodes,['Suite/testA()']), ({'totalTestCount':2},nodes,['Suite/testA()']),
                ({'result':'Unknown'},nodes,['Suite/testA()']), ({}, {'testNodes':[]}, ['Suite/testA()']),
                ({}, {'testNodes':[{'nodeType':'Alien','result':'Passed'}]}, ['Suite/testA()'])]:
            with self.assertRaises(ValueError):
                parse_xcode_results({**summary, **delta}, detail, required)

    def test_xcode_protocol_fixture_requires_every_requested_destination(self):
        from pusula import verify

        destinations = ['platform=iOS Simulator,id=first', 'platform=iOS Simulator,id=second']
        config = {'kind':'xcode', 'protected_paths':['AppTests','Local.xctestplan'], 'project':'Demo.xcodeproj', 'scheme':'Demo', 'test_plan':'Local',
                  'destinations':destinations, 'expected_test_ids':['Suite/testA()']}
        (self.project / 'Demo.xcodeproj').mkdir()
        device_override = {}
        def protocol(args, project, folder, label, timeout, **callbacks):
            out, err = folder / (label + '.stdout'), folder / (label + '.stderr')
            err.write_text('')
            result = {}
            if label in ('target-0', 'target-1'):
                bundle = Path(args[args.index('-resultBundlePath') + 1])
                bundle.mkdir()
                (bundle / 'Info.plist').write_bytes(b'protocol fixture')
            if label.endswith(('-summary', '-tests')):
                index = int(label.split('-')[1])
                device = {'deviceId': device_override.get(index, ('first','second')[index]),
                          'platform':'iOS Simulator','osVersion':'17.4','deviceName':'Demo'}
                if label.endswith('-summary'):
                    result = dict(totalTestCount=1, passedTests=1, failedTests=0, skippedTests=0,
                                  expectedFailures=0, result='Passed', devicesAndConfigurations=[{'device':device}])
                else:
                    result = {'devices':[device], 'testNodes':[{'nodeType':'Test Case','nodeIdentifier':'Suite/testA()',
                               'result':'Passed'}]}
            out.write_text(json.dumps(result))
            return {'label':label, 'argv':list(map(str,args)), 'exit_code':0}, out, err

        with patch.object(verify, '_run', protocol):
            receipt = verify_candidate(self.project, config, self.base / 'matrix')
            self.assertEqual(receipt['status'], 'passed', receipt)
            self.assertTrue(receipt_is_current(receipt, self.project))
            self.assertEqual(receipt['tests_run'], 2)
            (Path(receipt['evidence_dir']) / 'target-1.xcresult' / 'Info.plist').unlink()
            self.assertFalse(receipt_is_current(receipt, self.project))
            device_override[1] = 'first'
            receipt = verify_candidate(self.project, config, self.base / 'wrong-target')
            self.assertEqual(receipt['status'], 'blocked', receipt)
            self.assertEqual(receipt['verified_destinations'], destinations[:1])

    def test_ignored_source_changes_and_metadata_fingerprints(self):
        (self.project / '.gitignore').write_text('local-input\n')
        source = self.project / 'local-input'
        source.write_text('before')
        first = candidate_fingerprint(self.project)
        source.write_text('after')
        self.assertNotEqual(first, candidate_fingerprint(self.project))

    def test_missing_xcodebuild_after_successful_git(self):
        import shutil
        with tempfile.TemporaryDirectory() as path:
            (Path(path) / 'git').symlink_to(shutil.which('git'))
            (self.project / 'App.xcodeproj').mkdir()
            conf = {'kind':'xcode', 'protected_paths':['AppTests','Local.xctestplan'], 'project':'App.xcodeproj', 'scheme':'App', 'test_plan':'Release',
                    'destinations':['platform=iOS Simulator,id=test'], 'expected_test_ids':['App/test()']}
            with patch.dict(os.environ, {'PATH':path}):
                receipt = verify_candidate(self.project, conf, self.base / 'no-xcode')
            self.assertIsNotNone(receipt['fingerprint_before'])
            self.assertEqual(receipt['status'], 'blocked')
            self.assertIn('xcodebuild', ' '.join(receipt['diagnostics']))
