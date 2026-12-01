"""The HTTP workspace never falls back to its migration/backup owner identity."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def runtime_configuration():
    config = json.loads((ROOT / '.local-data/runtime-database.json').read_text(encoding='utf-8'))
    if config.get('user') != 'haven_workspace_local' or config.get('host') != '127.0.0.1':
        raise ValueError('Invalid local runtime identity.')
    return config
