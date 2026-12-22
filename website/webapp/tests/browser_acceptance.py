"""Explicit browser acceptance entry; pytest owns C-drive storage and retention."""
import importlib
import sys
import tempfile

import pytest

from .run_acceptance import BROWSERS


@pytest.mark.parametrize('module', BROWSERS)
def test_browser_acceptance(module, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    monkeypatch.setattr(sys, 'argv', [module])
    importlib.import_module('webapp.tests.' + module).main()
