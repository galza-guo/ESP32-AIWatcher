#!/usr/bin/env python3
"""Collector fixtures: never inspect personal usage/session files or serial devices."""
from __future__ import annotations
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'host'))

class CollectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        spec = importlib.util.spec_from_file_location('desk_monitor', ROOT / 'host/desk_monitor.py')
        self.mod = importlib.util.module_from_spec(spec)
        sys.modules['desk_monitor'] = self.mod
        with patch.object(Path, 'home', return_value=self.root), patch.dict(os.environ, {'XDG_STATE_HOME': str(self.root)}):
            spec.loader.exec_module(self.mod)

    def test_cpu_times(self):
        with patch.object(self.mod, '_read_text', return_value='cpu 100 20 30 400 50 6 7 8\n'):
            self.assertEqual(self.mod.cpu_times(), (450, 621))

    def test_mem_percent(self):
        with patch.object(self.mod, '_read_text', return_value='MemTotal: 1000 kB\nMemAvailable: 250 kB\n'):
            self.assertEqual(self.mod.mem_percent(), 75)

    def test_missing_memory_metric_is_unknown_not_full(self):
        with patch.object(self.mod, '_read_text', return_value='MemTotal: 1000 kB\n'):
            self.assertIsNone(self.mod.mem_percent())

    def test_hwmon_and_sample(self):
        collector = self.mod.Collector()
        with patch.object(self.mod, 'cpu_times', side_effect=[(100, 200), (150, 300)]), \
             patch.object(self.mod, 'mem_percent', return_value=25), \
             patch.object(self.mod, 'hwmon_map', return_value={}), \
             patch.object(self.mod, 'read_counters', return_value={}):
            collector.sample_sys(); collector.sample_sys()
        snapshot = collector.snapshot()
        self.assertEqual(snapshot['sys']['cpu'], 50)
        self.assertEqual(snapshot['history']['mem'], [25, 25])
        self.assertIsNone(snapshot['sys']['temp'])

    def test_ai_labels(self):
        rows = self.mod.load_ai()['providers']
        self.assertEqual([row['id'] for row in rows], ['codex', 'grok', 'minimax'])
        self.assertEqual(rows[1]['label'], 'Grok')

    def test_malformed_provider_numbers_do_not_stop_serial_output(self):
        self.mod.USAGE_DIR.mkdir(parents=True)
        (self.mod.USAGE_DIR / 'codex.json').write_text(json.dumps({
            'todayTotalTokens': 'not-a-number', 'todayPrompts': {}, 'todaySessions': 'Infinity',
            'limits': [{'percent': 'NaN'}, {'percent': 150}, {'percent': -2}],
            'recentDays': [{'messageCount': []}]
        }))
        collector = self.mod.Collector()
        row = collector.ai['providers'][0]
        self.assertEqual([row['todayTokens'], row['todayPrompts'], row['todaySessions']], [0, 0, 0])
        self.assertEqual([r['percent'] for r in row['limits']], [0, 100, 0])
        self.assertNotIn('NaN', collector.serial_ai_line().decode())
        self.assertNotIn('Infinity', collector.serial_ai_line().decode())

    def test_non_list_usage_rows_are_ignored(self):
        self.mod.USAGE_DIR.mkdir(parents=True)
        (self.mod.USAGE_DIR / 'minimax.json').write_text('{"limits": 7, "recentDays": true}')
        row = self.mod.load_ai()['providers'][2]
        self.assertEqual(row['limits'], []); self.assertEqual(row['recent'], [])

    def test_malformed_grok_session_shape_and_cost_are_ignored(self):
        self.mod.GROK_SESSIONS.mkdir(parents=True)
        path = self.mod.GROK_SESSIONS / 'usage.json'
        for session in [[], 'bad', {'costUsdTicks': float('inf')}, {'costUsdTicks': -2}]:
            path.write_text(json.dumps({'session': session, 'updatedAt': '2026-11-04'}))
            self.assertEqual(self.mod.grok_today_usd(), 0)

    def test_network_serial_payload(self):
        collector = self.mod.Collector()
        collector.network = {'down': 1234.7, 'up': None, 'rx': 2**40, 'tx': 2**39}
        message = json.loads(collector.serial_sys_line())
        self.assertEqual(message['nd'], 1235)
        self.assertIsNone(message['nu'])
        self.assertEqual(message['nr'], 2**40)
        self.assertEqual(message['nt'], 2**39)

if __name__ == '__main__':
    unittest.main()
