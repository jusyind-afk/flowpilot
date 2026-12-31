import os
import unittest
from unittest.mock import patch

import httpx
import telemetry


class UsageTests(unittest.IsolatedAsyncioTestCase):
    async def test_opt_in_and_no_user_data(self):
        with patch.dict(os.environ, {'FLOWPILOT_TRACEDOCK':'0'}), patch('telemetry.httpx.AsyncClient') as client:
            await telemetry.record('mock', 3, 9, 4, 200)
            client.assert_not_called()
            os.environ['FLOWPILOT_TRACEDOCK'] = '1'
            os.environ['FLOWPILOT_INPUT_RATE'] = '1.25'
            post = client.return_value.__aenter__.return_value.post
            post.return_value = httpx.Response(201, request=httpx.Request('POST','http://localhost'))
            await telemetry.record('mock', 3, 9, 4, 200)
            self.assertFalse(client.call_args.kwargs['trust_env'])
            self.assertEqual(post.await_args.args, ('http://127.0.0.1:8000/api/events',))
            data = post.await_args.kwargs['json']
            self.assertEqual(data['input_usd_per_million'], '1.25')
            self.assertEqual(set(data), {'model','input_tokens','output_tokens','latency_ms',
                                         'status','input_usd_per_million','output_usd_per_million'})
            post.side_effect = httpx.ConnectError('down')
            with self.assertLogs('telemetry', level='WARNING'):
                await telemetry.record('mock', 3, 9, 4, 200)
