"""Exercise interrupted requests and history reconstruction without any providers."""
import argparse
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run


class ResumeTest(unittest.IsolatedAsyncioTestCase):
    async def test_restore_prior_turn(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            args = argparse.Namespace(out=out, resume=True, no_judge=True, case=['mt_013'],
                                      limit=None, dry_run=False)
            calls = []
            async def simulate(args, records, requests, cache, **kwargs):
                request = requests[0]
                n = request['memory']['number']
                calls.append(n)
                if len(calls) == 2:
                    raise RuntimeError('test interruption')
                if n == 2:
                    self.assertIn('t1_task_1', request['memory']['records'])
                pid = '5447fa544792d93be7a5f1d1'
                places = [dict(status='not_found', matches=[])] if n == 1 else [
                    dict(status='matched', matches=[dict(poi_id=pid)])]
                task = dict(agent=run.G, id='task_1', status='completed',
                            result=dict(places=places, answer='fixture'))
                result = dict(routing={}, task_results=[task],
                              _memory=dict(number=n, records=[dict(id=f't{n}_task_1')]))
                run.core.save_report(cache/request['case_id']/'result.json',
                                     dict(status='completed', result=result))

            def sandbox(pipeline):
                pipeline.repo, pipeline.labels, pipeline.alias = object(), object(), 'test'

            with patch.object(run.core.Pipeline,'prepare',sandbox), patch.object(
                    run.core.execution,'execute',simulate):
                self.assertEqual(await run.main(args), 1)
                self.assertFalse((out/'summary.json').exists())
                self.assertEqual(await run.main(args), 0)
                self.assertEqual(await run.main(args), 0)
                self.assertEqual(calls, [1, 2, 2])
                self.assertEqual(run.core.read(out/'summary.json')['statuses'], {'passed':1})


if __name__ == '__main__':
    unittest.main()
