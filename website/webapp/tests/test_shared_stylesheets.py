"""Shared materials preserve import order, media boundaries and cache identity."""
import hashlib
from pathlib import Path
import re

import pytest

from webapp.stylesheets import read_stylesheet
from webapp.assets import VersionedStaticFiles
from webapp.combinations import bundles


def test_imports_expand_in_place_with_media_and_reject_cycles(tmp_path):
    shared=tmp_path/'shared.css';shared.write_text('.a{color:red}')
    wrapper=tmp_path/'wrapper.css'
    wrapper.write_text(".first{}@import url('/static/shared.css?v=old') (min-width:768px);.last{}")
    assert read_stylesheet(wrapper,tmp_path)=='.first{}@media (min-width:768px){\n.a{color:red}\n}.last{}'
    shared.write_text("@import url('/static/wrapper.css');")
    with pytest.raises(ValueError,match='Circular'):read_stylesheet(wrapper,tmp_path)


def test_shared_materials_reach_shell_and_protected_bundle_with_fresh_import_versions():
    static=Path(__file__).parents[1]/'static'
    shared=(static/'beach-materials.css').read_bytes()
    version=hashlib.sha256(shared).hexdigest()[:20]
    for name in ('beach-glass.css','mobile-material.css'):
        source=(static/name).read_text(encoding='utf-8')
        assert '/static/beach-materials.css?v='+version in source
        assert source.index('@import')<source.index('{')
    shell=VersionedStaticFiles(static)
    protected=bundles()['condition-analysis.css'][0]
    for content in (shell.site_css,protected):
        assert b'@import' not in content
        assert b'@media (min-width:768px)' in content
        assert b'--beach-paper:rgba(255,255,255,.98)' in content
    # Mobile still overrides the full shell bundle, rather than moving earlier.
    html=shell.index
    assert html.index('/static/site.css')<html.index('id="mobile-material"')
    assert re.search(r'id="mobile-material"[^>]+media="\(max-width:767px\)"',html)
