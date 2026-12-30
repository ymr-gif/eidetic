"""Word and Excel files that unpack to far more than they weigh are not opened."""
import os
import sys
import zipfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

from services import processor

READERS = [("a.docx", "_extract_docx"), ("a.xlsx", "_extract_excel")]


def _packed(path, part, size):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(part, b"a" * size)
    return str(path)


@pytest.mark.parametrize("name,reader", READERS)
@pytest.mark.parametrize("part,size", [("word/document.xml", 41 << 20), ("media/x.bin", 201 << 20)])
def test_small_file_that_unpacks_huge_is_never_opened(tmp_path, monkeypatch, name, reader, part, size):
    monkeypatch.setattr(processor, reader, lambda p: pytest.fail("opened"))
    path = _packed(tmp_path / name, part, size)
    assert os.path.getsize(path) < 1 << 20
    assert processor.extract_text(path, "") == ""


@pytest.mark.parametrize("name,reader", READERS)
def test_normal_size_is_read(tmp_path, monkeypatch, name, reader):
    monkeypatch.setattr(processor, reader, lambda p: "text")
    assert processor.extract_text(_packed(tmp_path / name, "word/document.xml", 1 << 20), "") == "text"


def test_a_real_word_file_is_read(tmp_path):
    docx = pytest.importorskip("docx")
    d = docx.Document()
    d.add_paragraph("hello from word")
    d.save(tmp_path / "a.docx")
    assert "hello from word" in processor.extract_text(str(tmp_path / "a.docx"), "")


def test_xml_with_a_picture_name_still_counts(tmp_path):
    assert processor._office_file_too_big(_packed(tmp_path / "a.docx", "word/photo.png", 41 << 20))


def test_big_real_pictures_do_not_count_as_xml(tmp_path):
    path = tmp_path / "a.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/photo.png", b"\x89PNG\r\n\x1a\n" + b"a" * (41 << 20))
        z.writestr("word/document.xml", b"<a/>")
    assert not processor._office_file_too_big(path)


def test_one_long_text_in_many_cells_stops_early(tmp_path, monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")
    monkeypatch.setattr(processor, "_OFFICE_MAX_CHARS", 10_000)
    wb = openpyxl.Workbook()
    for _ in range(500):
        wb.active.append(["x" * 1000])
    wb.save(tmp_path / "a.xlsx")
    text = processor.extract_text(str(tmp_path / "a.xlsx"), "")
    assert len(text) < 12_000 and text.endswith(processor._CUT_NOTE)


def test_word_table_that_claims_a_billion_columns(tmp_path):
    docx = pytest.importorskip("docx")
    d = docx.Document()
    t = d.add_table(rows=3, cols=2)
    for i, words in enumerate([("Glaze", "Cone"), ("Moss", "6"), ("", "10")]):
        t.rows[i].cells[0].text, t.rows[i].cells[1].text = words
    t.cell(1, 0).merge(t.cell(2, 0))
    t.rows[0]._tr.tc_lst[1].grid_span = 1_000_000_000
    d.save(tmp_path / "a.docx")
    text = processor.extract_text(str(tmp_path / "a.docx"), "")
    assert text.splitlines() == ["Glaze | Cone", "--- | ---", "Moss | 6", "Moss | 10"]


def test_a_broken_part_does_not_skip_the_size_check(tmp_path):
    path = tmp_path / "a.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("aaaa", b"x")
        z.writestr("word/document.xml", b"a" * (41 << 20))
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b"aaaa", b"bbbb", 1))  # its two names no longer match
    assert processor._office_file_too_big(path)


def test_empty_rows_count(tmp_path, monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")
    monkeypatch.setattr(processor, "_OFFICE_MAX_CELLS", 1000)
    wb = openpyxl.Workbook()
    wb.active["A1"], wb.active["A500000"] = "first", "last"
    wb.save(tmp_path / "a.xlsx")
    text = processor.extract_text(str(tmp_path / "a.xlsx"), "")
    assert "first" in text and "last" not in text and text.endswith(processor._CUT_NOTE)
