"""Short deployment fence; never changes a run or resumes a stopped task."""
import json
from pathlib import Path
import time

FENCE = '.release-maintenance.json'


def updating(root):
    try:
        value=json.loads((Path(root)/FENCE).read_text(encoding='utf-8'))
        return time.time()<float(value['expires_at'])
    except FileNotFoundError:
        return False
    except (OSError,ValueError,TypeError,KeyError):
        return True


