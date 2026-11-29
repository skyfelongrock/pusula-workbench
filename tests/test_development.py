import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from pusula.development import (development_prompt, load_project, prepare_candidate, protected_baseline_errors,
                                register_project,
                                validate_development_output)


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / 'workspace'
        self.project = self.root / 'user-project'
        self.project.mkdir()
        (self.project / 'domain.py').write_text('initial\n')
        (self.project / 'tests').mkdir()
        (self.project / 'tests' / 'test_domain.py').write_text(
            'import unittest\nclass Domain(unittest.TestCase):\n    def test_rule(self):\n        self.assertTrue(True)\n')
        (self.project / 'tests' / 'cases.json').write_text('[1]')
        for args in (['init','-q'], ['add','.'], ['-c','user.name=Test','-c','user.email=test@local.invalid',
                                                 'commit','-qm','initial']):
            subprocess.run(['git', *args], cwd=self.project, check=True)
        self.spec = {'title':'Domain','goal':'Improve rule','requirements':[
            {'id':'R1','description':'Run rule','test_ids':['test_domain.Domain.test_rule']}]}
        self.config = {'kind':'unittest','expected_tests':['test_domain.Domain.test_rule']}

    def register(self):
        return register_project(self.workspace, self.project, self.spec, self.config)

    def test_register_load_prepare_reuse_dirty_candidate(self):
        manifest = self.register()
        self.assertEqual(load_project(self.workspace), manifest)
        candidate = prepare_candidate(self.workspace, manifest)
        self.assertNotEqual(candidate, self.project)
        (candidate / 'domain.py').write_text('edit\n')
        self.assertEqual(prepare_candidate(self.workspace, manifest), candidate)
        self.assertEqual((self.project / 'domain.py').read_text(), 'initial\n')
        self.assertIn('Improve rule', development_prompt('task-id', manifest, candidate))
        output = dict(task_id='task-id', status='reported_complete',summary='Edit', changed_files=['domain.py'])
        self.assertEqual(validate_development_output(output, 'task-id', candidate), [])
        for changed in ['../user-project/domain.py','.git','/etc/passwd','missing.py']:
            self.assertTrue(validate_development_output({**output,'changed_files':[changed]}, 'task-id', candidate))

    def test_dirty_missing_binding_and_tamper_rejected(self):
        (self.project / 'unexpected').touch()
        with self.assertRaises(ValueError):
            self.register()
        (self.project / 'unexpected').unlink()
        manifest = self.register()
        self.spec['requirements'][0]['test_ids'] = ['test_other']
        with self.assertRaises(ValueError):
            self.register()
        path = self.workspace / 'projects' / (manifest['id']+'.json')
        data = json.loads(path.read_text())
        data['spec']['title']='replacement'
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            load_project(self.workspace)
        with self.assertRaises(ValueError):
            load_project(self.workspace, '../escape')

    def test_existing_imposter_candidate_rejected(self):
        manifest = self.register()
        impostor = self.workspace / 'candidates' / manifest['id']
        impostor.parent.mkdir(exist_ok=True)
        impostor.symlink_to(self.project, target_is_directory=True)
        with self.assertRaises(ValueError):
            prepare_candidate(self.workspace, manifest)

    def test_symlink_outside_project_blocks_before_worker_can_edit(self):
        manifest = self.register()
        candidate = prepare_candidate(self.workspace, manifest)
        (candidate / 'other_checkout').symlink_to(self.project, target_is_directory=True)
        with self.assertRaises(ValueError):
            prepare_candidate(self.workspace, manifest)

    def test_reject_attached_candidate_and_leave_original_head_untouched(self):
        manifest = self.register()
        candidate = prepare_candidate(self.workspace, manifest)
        subprocess.run(['git', 'switch', '-qc', 'user-branch'], cwd=candidate, check=True)
        with self.assertRaises(ValueError):
            prepare_candidate(self.workspace, manifest)
        head = subprocess.check_output(['git','rev-parse','HEAD'], cwd=self.project, text=True).strip()
        self.assertEqual(head, manifest['base_commit'])

    def test_refuse_nested_project_root_and_nested_workspace(self):
        (self.project / 'nested').mkdir()
        with self.assertRaises(ValueError):
            register_project(self.workspace, self.project / 'nested', self.spec, self.config)
        with self.assertRaises(ValueError):
            register_project(self.project / 'evidence', self.project, self.spec, self.config)

    def test_protect_tracked_tests_and_fixtures_allow_new_tests(self):
        manifest = self.register()
        candidate = prepare_candidate(self.workspace, manifest)
        self.assertEqual(set(manifest['protected_files']), {'tests/test_domain.py', 'tests/cases.json'})
        (candidate / 'tests' / 'test_extra.py').write_text('import unittest\n')
        self.assertEqual(protected_baseline_errors(manifest, candidate), [])
        baseline = candidate / 'tests' / 'test_domain.py'
        baseline.write_text(baseline.read_text().replace('self.assertTrue(True)', 'pass'))
        self.assertEqual(prepare_candidate(self.workspace, manifest), candidate)
        self.assertIn('tests/test_domain.py', ' '.join(protected_baseline_errors(manifest, candidate)))
        (candidate / 'tests' / 'cases.json').unlink()
        self.assertIn('tests/cases.json', ' '.join(protected_baseline_errors(manifest, candidate)))

    def test_protected_source_must_be_existing_and_tracked(self):
        self.config['start_dir'] = 'missing'
        with self.assertRaises(ValueError):
            self.register()
        self.config['start_dir'] = 'tests'
        self.config['pattern'] = 'absent*.py'
        with self.assertRaises(ValueError):
            self.register()

    def test_protected_paths_reject_symlink_and_changed_head(self):
        manifest = self.register()
        candidate = prepare_candidate(self.workspace, manifest)
        src = candidate / 'tests' / 'cases.json'
        src.unlink()
        src.symlink_to(self.project / 'tests' / 'cases.json')
        self.assertIn('tests/cases.json', ' '.join(protected_baseline_errors(manifest, candidate)))
        src.unlink()
        src.write_text('[1]')
        subprocess.run(['git','-c','user.name=Test','-c','user.email=test@local.invalid',
                        'commit','--allow-empty','-qm','different head'], cwd=candidate, check=True)
        self.assertIn('HEAD', ' '.join(protected_baseline_errors(manifest, candidate)))

    def test_xcode_registration_pins_named_test_plan_and_test_sources(self):
        self.config = {'kind':'xcode', 'project':'ReadingApp.xcodeproj', 'scheme':'ReadingApp',
                       'test_plan':'ReadingAppTests', 'expected_test_ids':['Suite/testA()'],
                       'destinations':['platform=iOS Simulator,id=first']}
        self.spec['requirements'][0]['test_ids'] = self.config['expected_test_ids']
        (self.project / 'ReadingAppTests').mkdir()
        test_path = 'ReadingAppTests/GoalTests.swift'
        plan_path = 'ReadingAppTests.xctestplan'
        (self.project / test_path).write_text('import XCTest\n')
        (self.project / plan_path).write_text('{}')
        subprocess.run(['git','add','.'], cwd=self.project, check=True)
        subprocess.run(['git','-c','user.name=Test','-c','user.email=test@local.invalid',
                        'commit','-qm','add iOS test inputs'], cwd=self.project, check=True)
        for invalid in (None, [], ['ReadingAppTests'], [plan_path], ['../ReadingAppTests',plan_path]):
            if invalid is not None:
                self.config['protected_paths'] = invalid
            with self.subTest(paths=invalid), self.assertRaises(ValueError):
                self.register()
        self.config['protected_paths'] = ['ReadingAppTests', plan_path]
        manifest = self.register()
        self.assertEqual(set(manifest['protected_files']), {test_path, plan_path})
