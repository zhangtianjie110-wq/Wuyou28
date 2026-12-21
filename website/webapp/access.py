"""Shared membership policy for HTTP requests and background execution."""
import re


def premium_access(user):
    return bool(user and not user['disabled'] and (user['role'] == 'admin' or user['is_vip']))


def premium_request(path, method):
    # Keep account, payment, homepage, and task stop/history management available.
    if path.startswith('/api/tasks'):
        if method == 'DELETE' or (method == 'PATCH' and re.fullmatch(r'/api/tasks/\d+', path)):
            return False  # Starting is checked separately after parsing the body.
        if method == 'GET' and (path == '/api/tasks' or re.fullmatch(r'/api/tasks/\d+/records', path)):
            return False
        return True
    return path == '/api/trends'
