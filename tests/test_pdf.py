import asyncio

import pytest

import scout.pdf
from scout.pdf import PdfError, pdf_text
from tests.pdfs import make_pdf


def test_text_from_a_pdf():
    found = asyncio.run(pdf_text(make_pdf("Opening hours: 9 to 5"), 1_000))
    assert found == {"title": "", "text": "Opening hours: 9 to 5", "cut": False}


def test_a_long_pdf_is_cut():
    found = asyncio.run(pdf_text(make_pdf("abcdefghij", pages=50), 100))
    assert found["cut"]
    assert len(found["text"]) == 100


@pytest.mark.parametrize(
    "data", [b"", b"<html>", b"%PDF-", b"%PDF-1.4\nrubbish", b"\0" * 99]
)
def test_something_that_is_not_a_readable_pdf(data):
    with pytest.raises(PdfError):
        asyncio.run(pdf_text(data, 100))


def test_a_pdf_that_hangs_is_stopped(monkeypatch):
    monkeypatch.setattr(scout.pdf, "SECONDS", 0.05)
    with pytest.raises(PdfError):
        asyncio.run(pdf_text(make_pdf("x"), 100))


def test_a_huge_file_is_refused(monkeypatch):
    monkeypatch.setattr(scout.pdf, "MAX_BYTES", 10)
    with pytest.raises(PdfError):
        asyncio.run(pdf_text(make_pdf("x"), 100))
