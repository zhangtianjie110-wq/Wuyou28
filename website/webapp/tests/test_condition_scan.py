"""Final leg equivalence and complete binary validation, including surrogates."""
import hashlib,struct
import pytest
from webapp.draw_archive import archive


@pytest.mark.parametrize('values',[[0,999],[1000],[65535],[0xd800],[0xd800,0xdc00]])
def test_archive_still_validates_every_code_unit(tmp_path,values):
    raw=struct.pack('<'+'H'*len(values),*values);path=tmp_path/'draws.bin';path.write_bytes(raw)
    if max(values)<=999:
        assert list(archive(path,hashlib.sha256(raw).hexdigest(),len(values)))==values
    else:
        with pytest.raises(ValueError,match='格式'):archive(path,hashlib.sha256(raw).hexdigest(),len(values))
