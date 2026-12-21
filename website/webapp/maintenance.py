"""Inspect or prune old generated test/build scratch directories in a workspace.

Default is read-only. Never operates on business data, runtime installs or backups.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import time


def linked(path):
    # Python 3.11 does not expose Path.is_junction on Windows.
    return path.is_symlink() or bool(getattr(path.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def candidates(workspace, *, days=7, keep=3, now=None):
    workspace = Path(workspace).absolute()
    if any(linked(p) for p in (workspace, *workspace.parents)):
        raise ValueError('工作目录不能使用链接路径')
    if not (workspace / 'webapp' / 'server.py').is_file():
        raise ValueError('请选择网站源码工作目录')
    cutoff = (time.time() if now is None else now) - max(7, days) * 86400
    tests = [p for p in workspace.iterdir() if p.name.startswith('.pytest-') and p.is_dir() and not linked(p)]
    build = []
    dist = workspace / 'dist'
    if dist.is_dir() and not linked(dist):
        for release in dist.iterdir():
            if release.is_dir() and not linked(release) and (release / 'runtime_payload_manifest.json').is_file():
                scratch = release / '_build'
                if scratch.is_dir() and not linked(scratch):
                    build.append(scratch)
    result = []
    for group in (tests, build):
        ordered = sorted(group, key=lambda p: p.stat().st_mtime, reverse=True)
        for path in ordered[max(3, keep):]:
            # Reject reparse points inside a candidate, including Windows junctions.
            newest = path.stat().st_mtime
            invalid = False
            for current, dirs, files in os.walk(path):
                for name in [*dirs, *files]:
                    item = Path(current) / name
                    if linked(item):
                        invalid = True
                        dirs[:] = []
                        break
                    newest = max(newest, item.stat().st_mtime)
                if invalid or newest >= cutoff:
                    break
            if not invalid and newest < cutoff:
                result.append(path)
    return result


def prune(workspace, *, apply=False, days=7, keep=3):
    paths = candidates(workspace, days=days, keep=keep)
    report = {'apply': apply, 'paths': [str(p) for p in paths], 'removed': [], 'errors': []}
    if apply:
        for path in paths:
            # Recheck freshness/links before each mutation; new output is protected.
            if path not in candidates(workspace, days=days, keep=keep):
                continue
            try:
                target = str(path)
                if os.name == 'nt':
                    target = '\\\\?\\' + target
                shutil.rmtree(target)
                report['removed'].append(str(path))
            except OSError as exc:
                report['errors'].append({'path': str(path), 'error': str(exc)})
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='网站测试/构建临时文件保留管理；默认只预览')
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    print(json.dumps(prune(args.workspace, apply=args.apply), ensure_ascii=False, indent=2))
