"""Take private book backups on this machine through upgrade and rollback.

Put version-1 JSON backups in backups/test-books/, which Git ignores. Without any,
as on GitHub, this is skipped. The starting release is origin/main, which is what a
push replaces; set PREVIOUS_REF to compare with another one.
"""
import os
import subprocess
import sys

import pytest

from conftest import ROOT

BACKUPS = sorted((ROOT / 'backups/test-books').glob('*.json'))


@pytest.mark.skipif(not BACKUPS, reason='No private backups in backups/test-books/')
@pytest.mark.parametrize('backup', BACKUPS, ids=lambda path: path.stem)
def test_real_book_survives_upgrade_and_rollback(backup):
    result = subprocess.run(
        [sys.executable, str(ROOT / 'tests/backup_compatibility.py'), '--backup', str(backup),
         '--previous-ref', os.environ.get('PREVIOUS_REF', 'origin/main')],
        capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
