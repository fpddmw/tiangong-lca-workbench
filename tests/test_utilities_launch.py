import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import launch
import utilities_tools


class UtilitiesLaunchTests(unittest.TestCase):
    def test_forwards_upstream_arguments_without_old_machine_or_metadata_gates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = root / 'lcia-auditor'
            binary.write_text('#!/bin/sh\nexit 0\n')
            binary.chmod(0o755)
            args = ['new-upstream-command', '--new-option', 'input.json']
            with patch.dict(os.environ, {'TIANGONG_UTILITIES_BIN': str(binary), 'CONN': 'private', 'TOKEN': 'private'}):
                command, env, cwd = utilities_tools.prepare(root, args)
            self.assertEqual(command, [str(binary), *args])
            self.assertEqual(cwd, root)
            self.assertNotIn('CONN', env)
            self.assertNotIn('TOKEN', env)

    def test_missing_installation_reports_only_selected_tool(self):
        with patch.dict(os.environ, {'TIANGONG_UTILITIES_BIN': '/absent/lcia-auditor'}):
            with self.assertRaisesRegex(ValueError, 'Utilities is not installed'):
                utilities_tools.prepare(Path('.'), ['--help'])

    def test_launch_normalizes_relative_cli_paths_against_caller_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            caller = Path(tmp)
            argv = [
                'dataset', 'process', 'validate',
                '--input', 'workspace/runs/CARD-1/proc.json',
                '--output=workspace/runs/CARD-1/out.json',
                '--reference-documents', 'workspace/sources/CARD-1/ref.json',
                '--json',
            ]
            normalized = launch.normalize_cli_path_args(argv, caller_cwd=caller)
            self.assertEqual(
                normalized,
                [
                    'dataset', 'process', 'validate',
                    '--input', str((caller / 'workspace/runs/CARD-1/proc.json').resolve()),
                    f"--output={(caller / 'workspace/runs/CARD-1/out.json').resolve()}",
                    '--reference-documents', str((caller / 'workspace/sources/CARD-1/ref.json').resolve()),
                    '--json',
                ],
            )
            # '-' and absolute paths remain untouched
            self.assertEqual(
                launch.normalize_cli_path_args(['--input', '-', '--output', '/abs/out.json'], caller_cwd=caller),
                ['--input', '-', '--output', '/abs/out.json'],
            )
