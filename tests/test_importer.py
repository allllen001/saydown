"""從文件匯入詞庫：Big5 純文字檔、Word 段落內換行、修稿模型沒開。"""

import io
import zipfile

import pytest
import requests

import importer


def test_decode_big5_and_utf16():
    text = "因材網與均一教育平台"
    assert importer.decode(text.encode("cp950")) == text
    assert importer.decode(text.encode("utf-8-sig")) == text
    assert importer.decode(text.encode("utf-16")) == text


def test_docx_line_break_separates_words(tmp_path):
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    xml = (f'<w:document {w}><w:body><w:p><w:r><w:t>學習扶助</w:t><w:br/><w:t>因材網</w:t>'
           f'<w:tab/><w:t>PaGamO</w:t></w:r></w:p></w:body></w:document>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    path = tmp_path / "a.docx"
    path.write_bytes(buf.getvalue())
    assert importer.extract_text(path) == "學習扶助\n因材網\tPaGamO"


def test_model_down_is_reported(monkeypatch):
    def down(*a, **k):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(importer.requests, "post", down)
    cfg = {"ollama_model": "m", "ollama_url": "http://127.0.0.1:1", "dictionary": []}
    with pytest.raises(importer.ModelUnavailable):
        importer.candidates("學習扶助計畫 PLC PLC", cfg)
