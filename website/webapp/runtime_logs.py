"""Bound server logs without retaining HTTP bodies, cookies or access logs."""
from copy import deepcopy
from uvicorn.config import LOGGING_CONFIG


def log_config(root):
    destination = root / 'logs'
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    config = deepcopy(LOGGING_CONFIG)
    config['formatters']['file'] = {'format': '%(asctime)s %(levelname)s %(name)s: %(message)s'}
    config['handlers']['file'] = {
        'class': 'logging.handlers.RotatingFileHandler', 'formatter': 'file',
        'filename': str(destination / 'website.log'), 'encoding': 'utf-8',
        'maxBytes': 2 * 1024**2, 'backupCount': 5,
    }
    config['root'] = {'handlers': ['file'], 'level': 'INFO'}
    # Launchers redirect stderr to a plain file, so leave routine server output
    # exclusively in the rotating handler rather than duplicating it there.
    config['loggers']['uvicorn']['handlers'] = ['file']
    return config
