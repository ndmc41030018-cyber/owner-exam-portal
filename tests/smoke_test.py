import importlib.util
import json
import os
import tempfile
import zipfile
from pathlib import Path


def load_server(tmpdir: Path):
    os.environ["DATA_DIR"] = str(tmpdir / "data")
    os.environ["UPLOAD_DIR"] = str(tmpdir / "uploads")
    os.environ["DB_PATH"] = str(tmpdir / "data" / "test.sqlite3")
    spec = importlib.util.spec_from_file_location("server", Path(__file__).parents[1] / "app" / "server.py")
    server = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(server)
    return server


def make_docx(path: Path) -> None:
    document = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t>1. Which letter is correct?</w:t></w:r></w:p>
    <w:p><w:r><w:t>A. Alpha</w:t></w:r></w:p>
    <w:p><w:r><w:rPr><w:b/></w:rPr><w:t>B. Beta</w:t></w:r></w:p>
  </w:body>
</w:document>"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="xml" ContentType="application/xml"/>
</Types>""")
        zf.writestr("word/document.xml", document)
        zf.writestr("word/_rels/document.xml.rels", """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"></Relationships>""")


def main() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as raw:
        tmpdir = Path(raw)
        server = load_server(tmpdir)
        server.init_db()
        docx = tmpdir / "sample.docx"
        make_docx(docx)
        count, warnings = server.import_docx(docx)
        assert count == 1, (count, warnings)
        questions = server.all_questions()
        assert len(questions) == 1
        assert questions[0]["answer_label"] == "B"
        choices = json.loads(questions[0]["choices_json"])
        assert [choice["label"] for choice in choices] == ["A", "B"]
        print("smoke test passed")


if __name__ == "__main__":
    main()
