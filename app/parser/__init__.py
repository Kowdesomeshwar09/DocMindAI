"""Layer 1 - document parsing.

    from app.parser import parse_document
    doc = parse_document("sample_documents/invoice.pdf")
"""

from app.parser.document_parser import parse_document, save_parsed_document
from app.parser.options import ParseOptions
from app.parser.schemas import PageResult, ParsedDocument, TableData, TextBlock

__all__ = [
    "parse_document",
    "save_parsed_document",
    "ParseOptions",
    "ParsedDocument",
    "PageResult",
    "TextBlock",
    "TableData",
]
