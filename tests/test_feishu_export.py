"""Synthetic Feishu exporter tests; no real document, login, or network."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

SCRIPTS = Path(__file__).resolve().parents[1] / ".github/scripts"
sys.path.insert(0, str(SCRIPTS))
from feishu_export import exporter
from feishu_export.convert.fs_doc_adapter import adapt_fs_doc_payload
from feishu_export.convert.markdown import render_block_tree
from feishu_export.convert.palette import empty_palette


def _text(value):
    return {"initialAttributedTexts": {
        "text": {"0": value}, "attribs": {"0": ""}}}


def _data(include_image=False, include_diagram=False):
    children = ["heading", "paragraph"]
    blocks = {
        "root": {"data": {"type": "page"}, "children": children},
        "heading": {"data": {"type": "heading1", "text": _text("Synthetic title")},
                    "parent_id": "root"},
        "paragraph": {"data": {"type": "text", "text": _text("Synthetic body")},
                      "parent_id": "root"},
    }
    if include_image:
        children.append("image")
        blocks["image"] = {"data": {"type": "image", "image": {
            "token": "synthetic-image-token", "name": "sample"}},
            "parent_id": "root"}
    if include_diagram:
        children.append("diagram")
        blocks["diagram"] = {"data": {"type": "diagram", "diagram": {
            "data": {"mxCellMap": {
                "cell": {"vertex": "1", "value": "Box", "style": "rounded=1;fillColor=#ffffff",
                         "mxGeometry": {"x": 0, "y": 0, "width": 80, "height": 40}},
            }, "mxCellList": ["cell"]}}}, "parent_id": "root"}
    return {"ok": True, "objToken": "synthetic-object-token",
            "host": "tenant.feishu.cn", "title": "Synthetic title",
            "data": {"block_map": blocks, "block_sequence": children}}


class FakeContext:
    class Settings:
        default_timeout = 30_000

    _timeout_settings = Settings()

    def cookies(self, urls=None):
        return []


class FakePage:
    def __init__(self, data):
        self.data = data
        self.url = "about:blank"
        self.redirect_to = None
        self.context = FakeContext()

    def goto(self, url, **kwargs):
        self.url = self.redirect_to or url

    def evaluate(self, expression):
        return self.data

    def set_default_timeout(self, timeout):
        pass

    def wait_for_timeout(self, timeout):
        pass


class FeishuExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_native_docx_and_wiki_export_only_markdown_package(self):
        for path in ("/docx/abcdefgh1234", "/wiki/abcdefgh1234"):
            with self.subTest(path=path):
                output = self.root / path.split("/")[1]
                page = FakePage(_data())
                with patch.object(exporter, "extract_page_palette", return_value={}):
                    result = exporter.export_document(
                        page, "https://tenant.feishu.cn" + path, output)
                with zipfile.ZipFile(result["package"]["path"]) as archive:
                    self.assertEqual({"document.md", "structure/meta.json"},
                                     set(archive.namelist()))
                    body = archive.read("document.md").decode()
                    self.assertIn("# Synthetic title", body)
                    self.assertIn("Synthetic body", body)
                    self.assertEqual("Synthetic title",
                                     json.loads(archive.read("structure/meta.json"))["title"])
                    self.assertNotIn(".pdf", " ".join(archive.namelist()))
                    self.assertNotIn(".html", " ".join(archive.namelist()))

    def test_image_token_is_downloaded_and_referenced_locally(self):
        output = self.root / "doc"
        page = FakePage(_data(include_image=True))
        with patch.object(exporter, "extract_page_palette", return_value={}), \
                patch.object(exporter, "_download", return_value=(b"\x89PNG\r\n\x1a\nfixture", "image/png")):
            result = exporter.export_document(
                page, "https://tenant.feishu.cn/docx/abcdefgh1234", output)
        with zipfile.ZipFile(result["package"]["path"]) as archive:
            body = archive.read("document.md").decode()
            image_name = next(name for name in archive.namelist() if name.startswith("images/"))
            self.assertIn(image_name, body)
            self.assertEqual(b"\x89PNG\r\n\x1a\nfixture", archive.read(image_name))

    def test_repeated_image_token_downloads_once_and_shares_asset(self):
        data = _data(include_image=True)
        data["data"]["block_map"]["root"]["children"].append("image-copy")
        data["data"]["block_map"]["image-copy"] = {
            "data": {"type": "image", "image": {"token": "synthetic-image-token"}},
            "parent_id": "root"}
        data["data"]["block_sequence"].append("image-copy")
        page = FakePage(data)
        output = self.root / "doc-repeat"
        with patch.object(exporter, "extract_page_palette", return_value={}), \
                patch.object(exporter, "_download", return_value=(b"\x89PNG\r\n\x1a\nfixture", "image/png")) as download:
            exporter.export_document(
                page, "https://tenant.feishu.cn/docx/abcdefgh1234", output)
        self.assertEqual(1, download.call_count)
        with zipfile.ZipFile(output / "archive.zip") as archive:
            self.assertEqual(1, sum(name.startswith("images/") for name in archive.namelist()))

    def test_diagram_is_rendered_as_referenced_svg(self):
        output = self.root / "doc-diagram"
        page = FakePage(_data(include_diagram=True))
        with patch.object(exporter, "extract_page_palette", return_value={}):
            exporter.export_document(
                page, "https://tenant.feishu.cn/docx/abcdefgh1234", output)
        with zipfile.ZipFile(output / "archive.zip") as archive:
            name = next(name for name in archive.namelist() if name.endswith(".svg"))
            body = archive.read("document.md").decode()
            self.assertIn(name, body)
            self.assertIn("<svg", archive.read(name).decode())

    def test_login_redirect_and_non_feishu_source_fail_closed(self):
        page = FakePage(_data())
        with self.assertRaisesRegex(exporter.FeishuExportError, "SOURCE_INVALID"):
            exporter.export_document(page, "https://example.com/docx/abcdefgh1234",
                                     self.root / "out")
        page.redirect_to = "https://accounts.feishu.cn/login"
        with self.assertRaisesRegex(exporter.FeishuExportError, "AUTH_REQUIRED"):
            exporter.export_document(page, "https://tenant.feishu.cn/docx/abcdefgh1234",
                                     self.root / "auth")
        page.redirect_to = "https://example.org/login"
        with self.assertRaisesRegex(exporter.FeishuExportError, "SOURCE_REDIRECTED"):
            exporter.export_document(page, "https://tenant.feishu.cn/docx/abcdefgh1234",
                                     self.root / "redirect")

    def test_signed_doc_payload_adapter_preserves_markdown_text(self):
        payload = {"blocks": {
            "blockId": "root", "type": 1,
            "blockAttr": {"page": {"elements": [{"text_run": {"content": "Signed title"}}]}},
            "childrens": [
                {"blockId": "heading", "type": 3,
                 "blockAttr": {"heading1": {"elements": [{"text_run": {"content": "Chapter"}}]}}},
                {"blockId": "body", "type": 2,
                 "blockAttr": {"text": {"elements": [{"text_run": {
                     "content": "Body", "text_element_style": {"bold": True}}}]}}},
            ],
        }}
        adapted = adapt_fs_doc_payload(payload, empty_palette())
        markdown = render_block_tree(adapted["tree"])["markdown"]
        self.assertEqual("Signed title", adapted["title"])
        self.assertIn("# Chapter", markdown)
        self.assertIn("**Body**", markdown)

    def test_signed_payload_export_packages_only_referenced_assets(self):
        payload = {"blocks": {
            "blockId": "root", "type": 1,
            "blockAttr": {"page": {"elements": [{"text_run": {"content": "Signed title"}}]}},
            "childrens": [
                {"blockId": "heading", "type": 3,
                 "blockAttr": {"heading1": {"elements": [{"text_run": {"content": "Chapter"}}]}}},
                {"blockId": "image-block", "type": 27,
                 "blockAttr": {"image": {"token": "image-token", "name": "lesson image"}}},
                {"blockId": "board-block", "type": 43,
                 "blockAttr": {"board": {"token": "board-token"}}},
            ],
        }}
        png = b"\x89PNG\r\n\x1a\nfixture"
        output = self.root / "signed"
        result = exporter.export_signed_payload(
            payload,
            "https://yitang.top/fs-doc/acl12345/doc12345?fromAcl=lesson-founder",
            output,
            image_assets={"image-token": (png, "image/png")},
            board_assets={"board-token": (png, "image/png")},
            palette=empty_palette(),
        )
        with zipfile.ZipFile(result["package"]["path"]) as archive:
            self.assertEqual(4, len(archive.namelist()))
            self.assertIn("# Chapter", archive.read("document.md").decode())
            body = archive.read("document.md").decode()
            self.assertIn("![lesson image](<images/", body)
            self.assertIn("![画板](<images/", body)
            meta = json.loads(archive.read("structure/meta.json"))
            self.assertEqual("https://yitang.top/fs-doc/acl12345/doc12345", meta["sourceUrl"])
            self.assertEqual("Signed title", meta["title"])
            self.assertNotIn("fromAcl", meta["sourceUrl"])

    def test_signed_payload_export_rejects_missing_referenced_image(self):
        payload = {"blocks": {
            "blockId": "root", "type": 1,
            "blockAttr": {"page": {"elements": [{"text_run": {"content": "Signed title"}}]}},
            "childrens": [{"blockId": "image-block", "type": 27,
                           "blockAttr": {"image": {"token": "missing-image"}}}],
        }}
        with self.assertRaisesRegex(exporter.FeishuExportError, "ASSET_DOWNLOAD_FAILED"):
            exporter.export_signed_payload(
                payload, "https://yitang.top/fs-doc/acl12345/doc12345",
                self.root / "missing", palette=empty_palette())


if __name__ == "__main__":
    unittest.main()
