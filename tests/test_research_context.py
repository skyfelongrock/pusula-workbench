import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from pusula.io import write_json
from pusula.pipeline import resume_workflow, run_research
from pusula.research import demo_analysis, demo_dataset, demo_review
from pusula.runtime import RuntimeResult, _ResultStream
from pusula.state import Store


class ResearchContextTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name) / 'state with spaces'
        self.source = Path(temp.name) / 'data.json'

    def invoke(self, *args):
        return subprocess.run(
            [sys.executable, '-X', 'utf8', '-m', 'pusula', '--workspace', str(self.workspace), '--json', *args],
            capture_output=True, encoding='utf-8', timeout=15,
        )

    def test_preflight_plans_multibyte_batches_without_creating_workspace(self):
        data = demo_dataset()
        for row in data['observations']:
            row['value'] = 'ç🙂' * 500
        write_json(self.source, data)
        result = self.invoke('research', '--dataset', str(self.source), '--allow-synthetic', '--preflight',
                             '--batch-bytes', '4500')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        plan = json.loads(result.stdout)['research_plan']
        self.assertEqual(plan['coverage']['metrics'], {'review': 2})
        self.assertIn('keyword_rank', plan['coverage']['missing_metrics'])
        self.assertEqual([item['observations'] for item in plan['batches']], [1, 1])
        self.assertTrue(all(item['metrics'] == {'review': 1} for item in plan['batches']))
        self.assertTrue(all(item['evidence_bytes'] <= 4500 for item in plan['batches']))
        self.assertEqual(plan['planned_model_calls'], 4)
        self.assertFalse(self.workspace.exists())

    def test_oversized_single_observation_names_row_and_stage(self):
        data = demo_dataset()
        data['observations'][0]['value'] = '🙂' * 4000
        write_json(self.source, data)
        result = self.invoke('research', '--dataset', str(self.source), '--allow-synthetic', '--preflight',
                             '--batch-bytes', '4096')
        self.assertEqual(result.returncode, 2)
        error = json.loads(result.stdout)
        self.assertEqual(error['stage'], 'research_preflight')
        self.assertIn('demo-review-negative', error['error'])
        self.assertIn('4096', error['error'])

    def test_checkpoint_keeps_batch_budget_and_reuses_analysis(self):
        data = demo_dataset()
        store = Store(self.workspace)
        self.addCleanup(store.close)
        with store.lock():
            first = run_research(store, data, engine='demo', allow_synthetic=True,
                                 batch_bytes=4500, pause_after_analysis=True)
            second = resume_workflow(store, first['workflow_id'])
        self.assertEqual(second['workflow_id'], first['workflow_id'])
        self.assertEqual(second['research_plan']['batch_bytes'], 4500)
        self.assertEqual(second['tasks'][0]['attempt_count'], 1)
        self.assertEqual(second['research_plan']['reviewed_batches'], 1)

    def test_legacy_workflow_can_resume_and_export_ideas(self):
        from pusula.product import list_opportunities

        store = Store(self.workspace)
        self.addCleanup(store.close)
        with store.lock():
            first = run_research(store, demo_dataset(), engine='demo', allow_synthetic=True,
                                 batch_bytes=None, pause_after_analysis=True)
            resumed = resume_workflow(store, first['workflow_id'])
            ideas = list_opportunities(store, first['workflow_id'], allow_synthetic=True)
        self.assertIsNone(resumed['research_plan']['batch_bytes'])
        self.assertEqual(resumed['tasks'][0]['task_id'], first['tasks'][0]['task_id'])
        self.assertEqual(resumed['tasks'][0]['attempt_count'], 1)
        self.assertEqual(len(ideas), 1)

    def test_context_failure_diagnosis_points_at_stage_and_attempt(self):
        class ContextFull:
            def run(self, *args, **kwargs):
                return RuntimeResult(None, None, 'Context exceeded', 'context_limit', False, 1, None)

        store = Store(self.workspace)
        self.addCleanup(store.close)
        with store.lock():
            result = run_research(store, demo_dataset(), allow_synthetic=True, runtime=ContextFull())
        task_id = result['tasks'][0]['task_id']
        completed = self.invoke('diagnose', '--task', task_id)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        task = json.loads(completed.stdout)['tasks'][0]
        self.assertEqual((task['kind'], task['batch_number'], task['failure_kind']), ('analysis', 1, 'context_limit'))
        self.assertIn('--batch-bytes', ' '.join(task['guidance']))
        self.assertNotIn('retry', task['commands'])
        context_path = Path(task['attempts'][0]['files']['context.json'])
        self.assertGreater(json.loads(context_path.read_text(encoding='utf-8'))['prompt_bytes'], 0)
        shared = self.invoke('diagnose', '--share')
        self.assertEqual(shared.returncode, 0, shared.stdout + shared.stderr)
        entry = json.loads(shared.stdout)['steps'][1]
        self.assertEqual(entry['attempts'][0]['error_code'], 'context_limit')
        self.assertNotIn('Context exceeded', shared.stdout)

    def test_oversized_analysis_is_retried_before_review(self):
        data = demo_dataset()

        class VerbosePeer:
            calls = 0

            def run(self, prompt, *, schema, **kwargs):
                self.calls += 1
                task_id = re.search(r'Task ID: "([a-f0-9]{32})"', prompt)[1]
                if self.calls == 1:
                    output = demo_analysis(task_id, data)
                    output['claims'] *= 16
                    output['claims'] = [{**claim, 'text': '🙂' * 580} for claim in output['claims'][:21]]
                elif 'verdict' not in schema['properties']:
                    self.analysis = demo_analysis(task_id, data)
                    output = self.analysis
                else:
                    output = demo_review(task_id, data, self.analysis)
                return RuntimeResult(output, None, None, None, False, 0, None)

        store = Store(self.workspace)
        self.addCleanup(store.close)
        with store.lock():
            result = run_research(store, data, allow_synthetic=True, runtime=VerbosePeer())
        self.assertEqual(result['status'], 'ready_for_review')
        self.assertEqual([t['attempt_count'] for t in result['tasks']], [2, 1])
        attempts = store.attempts(result['tasks'][0]['task_id'])
        self.assertIn('the critique handoff allows 40000 UTF-8 bytes', attempts[0]['error'])

    def test_provider_context_overflow_is_not_retried_as_a_protocol_error(self):
        session_id = str(uuid4())
        stream = _ResultStream(session_id)
        event = {'type': 'result', 'session_id': session_id, 'subtype': 'error_during_execution',
                 'is_error': True, 'permission_denials': [], 'api_error_status': 400,
                 'errors': ['Prompt is too long: limit reached']}
        stream.feed((json.dumps(event) + '\n').encode())
        result = stream.outcome(1, '', None)
        self.assertEqual(result.error_kind, 'context_limit')
        self.assertFalse(result.retryable)

    def test_context_overflow_in_startup_stderr_survives_non_json_output(self):
        stream = _ResultStream(str(uuid4()))
        stream.feed(b'Claude could not start\n')
        result = stream.outcome(1, 'Error: context length exceeded', None)
        self.assertEqual(result.error_kind, 'context_limit')
        self.assertFalse(result.retryable)

    def test_share_log_tracks_the_run_and_keeps_free_text_opt_in(self):
        data = demo_dataset()
        private = 'PRIVATE_MODEL_NOTE staging-token-123'

        class ReviewPeer:
            def run(self, prompt, *, schema, **kwargs):
                task_id = re.search(r'Task ID: "([a-f0-9]{32})"', prompt)[1]
                if 'verdict' in schema['properties']:
                    output = demo_review(task_id, data, self.analysis)
                    output['verdict'] = 'needs_more_data'
                    output['issues'][0]['description'] = private
                else:
                    output = self.analysis = demo_analysis(task_id, data)
                return RuntimeResult(output, None, None, None, False, 0, None)

        store = Store(self.workspace)
        self.addCleanup(store.close)
        with store.lock():
            run = run_research(store, data, allow_synthetic=True, runtime=ReviewPeer())
        shared = self.invoke('diagnose', '--share')
        self.assertEqual(shared.returncode, 0, shared.stdout + shared.stderr)
        self.assertNotIn(private, shared.stdout)
        self.assertNotIn(str(self.workspace.name), shared.stdout)
        self.assertNotIn('https://example.com', shared.stdout)
        log = json.loads(shared.stdout)
        self.assertEqual(log['workflow_id'], run['workflow_id'])
        self.assertEqual(log['result'], 'needs_more_data')
        self.assertEqual([step['stage'] for step in log['steps']], ['preflight', 'analysis', 'review', 'report'])
        self.assertIn('keyword_rank', log['coverage']['missing_metrics'])
        review = log['steps'][2]
        self.assertEqual(review['verdict'], 'needs_more_data')
        self.assertEqual(review['issue_counts'], {'warning': 1})
        self.assertGreater(review['attempts'][0]['prompt_bytes'], 0)
        notes = self.invoke('diagnose', '--share', '--workflow-id', run['workflow_id'], '--include-notes')
        self.assertEqual(notes.returncode, 0, notes.stdout + notes.stderr)
        self.assertIn(private, notes.stdout)

    def test_share_log_tracks_input_failure_before_a_task_exists(self):
        bad_path = self.source.with_name('private-path.txt')
        run = self.invoke('research', '--dataset', str(bad_path))
        self.assertEqual(run.returncode, 2)
        shared = self.invoke('diagnose', '--share')
        self.assertEqual(shared.returncode, 0, shared.stdout + shared.stderr)
        self.assertNotIn(bad_path.name, shared.stdout)
        log = json.loads(shared.stdout)
        self.assertEqual(log['result'], 'blocked')
        self.assertIsNone(log['workflow_id'])
        self.assertEqual(log['steps'][0]['error_code'], 'dataset_missing')

    def test_share_log_keeps_each_attempt_after_successful_retry(self):
        data = demo_dataset()

        class RetryPeer:
            def run(self, prompt, *, schema, **kwargs):
                task_id = re.search(r'Task ID: "([a-f0-9]{32})"', prompt)[1]
                if 'verdict' in schema['properties']:
                    output = demo_review(task_id, data, self.analysis)
                elif not hasattr(self, 'tried'):
                    self.tried = True
                    output = {'status': 'reported_complete'}
                else:
                    output = self.analysis = demo_analysis(task_id, data)
                return RuntimeResult(output, None, None, None, False, 0, None)

        store = Store(self.workspace)
        self.addCleanup(store.close)
        with store.lock():
            run_research(store, data, allow_synthetic=True, runtime=RetryPeer())
        shared = self.invoke('diagnose', '--share')
        self.assertEqual(shared.returncode, 0, shared.stdout + shared.stderr)
        log = json.loads(shared.stdout)
        self.assertEqual(log['result'], 'ready_for_review')
        attempts = log['steps'][1]['attempts']
        self.assertEqual([attempt['status'] for attempt in attempts], ['failed', 'accepted'])
        self.assertEqual(attempts[0]['failed_rules'], ['EVIDENCE-001'])

    def test_share_log_reports_pending_review_after_pause(self):
        store = Store(self.workspace)
        self.addCleanup(store.close)
        with store.lock():
            run = run_research(store, demo_dataset(), engine='demo', allow_synthetic=True,
                               pause_after_analysis=True)
        shared = self.invoke('diagnose', '--share')
        self.assertEqual(shared.returncode, 0, shared.stdout + shared.stderr)
        log = json.loads(shared.stdout)
        self.assertEqual(log['workflow_id'], run['workflow_id'])
        self.assertEqual(log['result'], 'paused')
        self.assertEqual(log['steps'][2], {'stage': 'review', 'batch_number': 1, 'status': 'pending'})
