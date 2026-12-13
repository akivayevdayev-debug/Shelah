"""
A minimal .docx writer for the chapter export (routes_library), built with
the standard library so the function bundle no longer carries python-docx
and lxml (~21 MB of every deployment).

A .docx is a zip of a few XML parts. This writes the four Word needs: the
content types, the package relationship, a style sheet with a Heading 1
style, and the document body. Hebrew paragraphs are marked right-to-left.
"""

import io
import re
import zipfile
from xml.sax.saxutils import escape

_HEBREW = re.compile(r"[֐-׿]")

# XML 1.0 forbids most control characters; Word refuses a file that has one.
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    "</Types>"
)

_PACKAGE_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/>'
    "</Relationships>"
)

_DOCUMENT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
    'Target="styles.xml"/>'
    "</Relationships>"
)

_STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<w:styles xmlns:w="{_W}">'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>'
    '<w:pPr><w:spacing w:after="120"/></w:pPr><w:rPr><w:sz w:val="24"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>'
    '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/>'
    '<w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/><w:outlineLvl w:val="0"/></w:pPr>'
    '<w:rPr><w:b/><w:sz w:val="32"/></w:rPr></w:style>'
    "</w:styles>"
)


def _paragraph(text, style=None):
    clean = _INVALID_XML.sub("", str(text))
    rtl = bool(_HEBREW.search(clean))
    props = ""
    if style or rtl:
        props = "<w:pPr>" + (f'<w:pStyle w:val="{style}"/>' if style else "") + ("<w:bidi/>" if rtl else "") + "</w:pPr>"
    run_props = "<w:rPr><w:rtl/></w:rPr>" if rtl else ""
    return f'<w:p>{props}<w:r>{run_props}<w:t xml:space="preserve">{escape(clean)}</w:t></w:r></w:p>'


class Document:
    """The few calls the export makes: add_heading, add_paragraph, save."""

    def __init__(self):
        self._body = []

    def add_heading(self, text, level=1):
        self._body.append(_paragraph(text, style="Heading1"))

    def add_paragraph(self, text):
        self._body.append(_paragraph(text))

    def save(self, stream):
        document = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document xmlns:w="{_W}"><w:body>'
            + "".join(self._body)
            + '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
            '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>'
            "</w:body></w:document>"
        )
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
            archive.writestr("_rels/.rels", _PACKAGE_RELS)
            archive.writestr("word/_rels/document.xml.rels", _DOCUMENT_RELS)
            archive.writestr("word/styles.xml", _STYLES)
            archive.writestr("word/document.xml", document)


def build(title, ref, lines):
    """The chapter export as .docx bytes in a BytesIO, rewound."""
    document = Document()
    document.add_heading(title or "Sh'elah Chapter", level=1)
    if ref:
        document.add_paragraph(ref)
    for idx, line in enumerate(lines, start=1):
        document.add_paragraph(f"Segment {line.get('segment') or idx}")
        if line.get("he"):
            document.add_paragraph(line["he"])
        if line.get("en"):
            document.add_paragraph(line["en"])
    buffer = io.BytesIO()
    document.save(buffer)
    buffer.seek(0)
    return buffer
