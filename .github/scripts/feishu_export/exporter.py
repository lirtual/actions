"""Export native Feishu document/Wiki blocks as Markdown plus local images.

The caller supplies an already managed Playwright page. This module does not
create a browser, load/copy a profile, or implement account login.
"""
from __future__ import annotations

import re
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from markdown_package import create_package
from feishu_export.assets import AssetSink, sniff_image_mime
from feishu_export.client_vars import evaluate_client_vars, media_download_urls
from feishu_export.convert.adapter import build_block_tree
from feishu_export.convert.diagram import apply_diagram_svgs
from feishu_export.convert.fs_doc_adapter import adapt_fs_doc_payload
from feishu_export.convert.markdown import render_block_tree
from feishu_export.convert.palette import empty_palette, extract_page_palette

MAX_ASSET_BYTES = 64 * 1024 * 1024
DOCUMENT_PATH = re.compile(r"^/(?:docx|docs|wiki)/[A-Za-z0-9_-]{8,}(?:/|$)")


class FeishuExportError(ValueError):
    """Stable error code; never includes page content, URL, or credentials."""


def _feishu_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise FeishuExportError("SOURCE_INVALID")
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme != "https" or not host or parsed.username or parsed.password or
                parsed.fragment or parsed.port not in (None, 443) or
                not DOCUMENT_PATH.match(parsed.path) or not _allowed_doc_host(host)):
            raise FeishuExportError("SOURCE_INVALID")
        return parsed
    except (ValueError, UnicodeError):
        raise FeishuExportError("SOURCE_INVALID") from None


def _allowed_host(host):
    return any(host == suffix or host.endswith("." + suffix)
               for suffix in ("feishu.cn", "larksuite.com", "feishucdn.com"))


def _allowed_doc_host(host):
    return any(host == suffix or host.endswith("." + suffix)
               for suffix in ("feishu.cn", "larksuite.com"))


def _page_host(page):
    try:
        host = (urlsplit(page.url).hostname or "").lower()
    except (TypeError, ValueError):
        host = ""
    if not _allowed_doc_host(host):
        raise FeishuExportError("SOURCE_REDIRECTED")
    return host


def _wait_ready(page, timeout_s=25):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        host = _page_host(page)
        parsed = urlsplit(page.url)
        if (re.search(r"(?:login|passport|accounts|sso)", parsed.path, re.I) or
                (parsed.hostname or "").lower().split(".", 1)[0] in
                {"login", "passport", "accounts", "sso"}):
            raise FeishuExportError("AUTH_REQUIRED")
        if DOCUMENT_PATH.match(parsed.path):
            return host
        page.wait_for_timeout(250)
    raise FeishuExportError("DOCUMENT_NOT_READY")


class _FeishuRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, new_url):
        try:
            old_host = (urlsplit(request.full_url).hostname or "").lower()
            new = urlsplit(new_url)
            if new.scheme != "https" or not _allowed_host((new.hostname or "").lower()):
                raise FeishuExportError("ASSET_SOURCE_INVALID")
            result = super().redirect_request(request, fp, code, msg, headers, new_url)
            if result and (new.hostname or "").lower() != old_host:
                result.remove_header("Cookie")
            return result
        except (ValueError, AttributeError):
            raise FeishuExportError("ASSET_SOURCE_INVALID") from None


def _download(urls, headers):
    opener = urllib.request.build_opener(_FeishuRedirect())
    for url in urls:
        try:
            parsed = urlsplit(url)
            if parsed.scheme != "https" or not _allowed_host((parsed.hostname or "").lower()):
                continue
            request = urllib.request.Request(url, headers=headers)
            with opener.open(request, timeout=30) as response:
                final = urlsplit(response.geturl())
                if final.scheme != "https" or not _allowed_host((final.hostname or "").lower()):
                    continue
                data = response.read(MAX_ASSET_BYTES + 1)
                if len(data) > MAX_ASSET_BYTES:
                    raise FeishuExportError("ASSET_TOO_LARGE")
                mime = sniff_image_mime(data)
                if mime and mime != "image/svg+xml":
                    return data, mime
        except FeishuExportError:
            raise
        except Exception:
            continue
    raise FeishuExportError("ASSET_DOWNLOAD_FAILED")


def _download_images(page, host, obj_token, image_items, board_items, sink):
    stream_base = ("feishu.cn" if host.endswith(".feishu.cn") or host == "feishu.cn"
                   else "larksuite.com" if host.endswith(".larksuite.com") or host == "larksuite.com"
                   else ".".join(host.split(".")[1:]) if host.count(".") >= 2 else host)
    urls = [f"https://{host}", f"https://internal-api-drive-stream.{stream_base}"]
    try:
        cookies = page.context.cookies(urls)
    except Exception:
        raise FeishuExportError("AUTH_REQUIRED") from None
    cookie_header = "; ".join(
        f"{item['name']}={item['value']}" for item in cookies
        if isinstance(item, dict) and item.get("name") is not None and item.get("value") is not None
    )
    headers = {"User-Agent": "Mozilla/5.0", "Referer": f"https://{host}/",
               "Origin": f"https://{host}"}
    if cookie_header:
        headers["Cookie"] = cookie_header

    markdown_replacements = {}
    saved_tokens = {}
    for item in image_items:
        token = str(item.get("token") or "")
        original = str(item.get("url") or "")
        if token and token in saved_tokens:
            markdown_replacements[f"feishu-asset://{token}"] = saved_tokens[token]
            if original:
                markdown_replacements[original] = saved_tokens[token]
            continue
        if original.startswith("http"):
            candidates = [original]
        elif token:
            candidates = media_download_urls(
                host, token, item.get("mountToken") or obj_token, is_image=True,
                width=item.get("width"), height=item.get("height"))
        else:
            continue
        data, mime = _download(candidates, headers)
        relative = sink.save_image(data, mime, token=token)
        if token:
            saved_tokens[token] = relative
        if token:
            markdown_replacements[f"feishu-asset://{token}"] = relative
        if original:
            markdown_replacements[original] = relative

    board_replacements = {}
    saved_boards = {}
    for item in board_items:
        token = str(item.get("token") or "")
        if not token:
            continue
        if token in saved_boards:
            board_replacements[f"<!--web-capture-board:{token}-->"] = (
                f"![画板](<{saved_boards[token]}>)")
            continue
        candidates = media_download_urls(host, token, obj_token, is_image=True)
        data, mime = _download(candidates, headers)
        relative = sink.save_image(data, mime, token="board:" + token)
        saved_boards[token] = relative
        board_replacements[f"<!--web-capture-board:{token}-->"] = f"![画板](<{relative}>)"
    return markdown_replacements, board_replacements


def export_document(page, source_url, output_dir, *, zip_path=None):
    """Use an existing managed page to export one native Feishu doc/Wiki.

    `page` must belong to the caller's existing browser session. The function
    navigates that page to `source_url`, writes only document.md and referenced
    images/, then creates the fixed compact archive package.
    """
    _feishu_url(source_url)
    output_dir = _prepare_output_dir(output_dir)

    try:
        page.goto(source_url, wait_until="domcontentloaded", timeout=30_000)
        host = _wait_ready(page)
        data = evaluate_client_vars(page, timeout_ms=180_000)
    except FeishuExportError:
        raise
    except Exception:
        raise FeishuExportError("DOCUMENT_UNAVAILABLE") from None

    if not isinstance(data, dict) or data.get("abort") == "need-login":
        raise FeishuExportError("AUTH_REQUIRED")
    source_data = data.get("data") or {}
    if not data.get("ok") or not isinstance(source_data.get("block_map"), dict):
        raise FeishuExportError("DOCUMENT_UNAVAILABLE")
    title = data.get("title")
    obj_token = str(data.get("objToken") or "")
    try:
        palette = extract_page_palette(page)
        tree = build_block_tree(source_data, obj_token, palette)
        rendered = render_block_tree(tree)
    except Exception:
        raise FeishuExportError("DOCUMENT_UNVERIFIED") from None
    title = str(title or "").strip()
    if not title or not rendered.get("markdown", "").strip():
        raise FeishuExportError("DOCUMENT_UNVERIFIED")

    sink = AssetSink(output_dir)
    try:
        image_replacements, board_replacements = _download_images(
            page, host, obj_token, rendered.get("images") or [],
            rendered.get("boards") or [], sink)
        markdown = rendered["markdown"]
        for source, target in image_replacements.items():
            markdown = markdown.replace(source, target)
        for source, target in board_replacements.items():
            markdown = markdown.replace(source, target)
        diagram_result = apply_diagram_svgs(
            markdown, rendered.get("diagrams") or [], sink=sink)
        if (len(diagram_result.get("images") or []) != len({
                item.get("blockId") for item in rendered.get("diagrams") or []
                if item.get("blockId")})):
            raise FeishuExportError("DIAGRAM_UNVERIFIED")
        markdown = diagram_result["markdown"]
        document = output_dir / "document.md"
        with document.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(markdown)
    except FeishuExportError:
        raise
    except Exception:
        raise FeishuExportError("ASSET_UNVERIFIED") from None

    package = Path(zip_path) if zip_path is not None else output_dir / "archive.zip"
    try:
        artifact = create_package(document, source_url, title, package)
    except Exception:
        raise FeishuExportError("PACKAGE_UNVERIFIED") from None
    return {"title": title, "package": artifact,
            "unsupported_blocks": rendered.get("unsupportedBlocks") or []}


def _prepare_output_dir(output_dir):
    output_dir = Path(output_dir)
    try:
        output_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if output_dir.is_symlink() or not output_dir.is_dir() or any(output_dir.iterdir()):
            raise FeishuExportError("OUTPUT_CONFLICT")
        output_dir.chmod(0o700)
    except FeishuExportError:
        raise
    except OSError:
        raise FeishuExportError("OUTPUT_UNAVAILABLE") from None
    return output_dir


def _canonical_metadata_url(source_url):
    """Drop source query tokens from archive metadata while preserving identity."""
    try:
        parsed = urlsplit(source_url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or
                parsed.password or parsed.fragment or parsed.port not in (None, 443)):
            raise FeishuExportError("SOURCE_INVALID")
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    except (TypeError, ValueError, UnicodeError):
        raise FeishuExportError("SOURCE_INVALID") from None


def export_signed_payload(payload, source_url, output_dir, *, image_assets=None,
                          board_assets=None, palette=None, zip_path=None):
    """Package a signed FS-doc payload already fetched by the private Skill.

    This boundary is intentionally data-only: it performs no login, token
    extraction, HTTP request, or browser-profile access. ``image_assets`` and
    ``board_assets`` map referenced block tokens to ``(bytes, mime_type)``.
    Only referenced assets are copied into the compact Markdown archive.
    """
    metadata_url = _canonical_metadata_url(source_url)
    output_dir = _prepare_output_dir(output_dir)
    try:
        adapted = adapt_fs_doc_payload(payload, palette if palette is not None else empty_palette())
        title = str(adapted.get("title") or "").strip()
        if not title:
            raise FeishuExportError("DOCUMENT_UNVERIFIED")
        rendered = render_block_tree(adapted["tree"])
        markdown = rendered.get("markdown") or ""
        if not markdown.strip():
            raise FeishuExportError("DOCUMENT_UNVERIFIED")
    except FeishuExportError:
        raise
    except Exception:
        raise FeishuExportError("DOCUMENT_UNVERIFIED") from None

    try:
        sink = AssetSink(output_dir)
        image_assets = image_assets or {}
        board_assets = board_assets or {}
        image_replacements = {}
        saved_tokens = {}
        for item in rendered.get("images") or []:
            token = str(item.get("token") or "")
            if not token:
                raise FeishuExportError("ASSET_UNVERIFIED")
            if token not in saved_tokens:
                asset = image_assets.get(token)
                if not isinstance(asset, (tuple, list)) or len(asset) != 2:
                    raise FeishuExportError("ASSET_DOWNLOAD_FAILED")
                saved_tokens[token] = sink.save_image(asset[0], asset[1], token=token)
            image_replacements[f"feishu-asset://{token}"] = saved_tokens[token]
            original = str(item.get("url") or "")
            if original:
                image_replacements[original] = saved_tokens[token]
        for source, target in image_replacements.items():
            markdown = markdown.replace(source, target)

        board_replacements = {}
        saved_boards = {}
        for item in rendered.get("boards") or []:
            token = str(item.get("token") or "")
            if not token:
                raise FeishuExportError("ASSET_UNVERIFIED")
            if token not in saved_boards:
                asset = board_assets.get(token)
                if not isinstance(asset, (tuple, list)) or len(asset) != 2:
                    raise FeishuExportError("ASSET_DOWNLOAD_FAILED")
                saved_boards[token] = sink.save_image(asset[0], asset[1], token="board:" + token)
            board_replacements[f"<!--web-capture-board:{token}-->"] = (
                f"![画板](<{saved_boards[token]}>)")
        for source, target in board_replacements.items():
            markdown = markdown.replace(source, target)

        diagram_result = apply_diagram_svgs(
            markdown, rendered.get("diagrams") or [], sink=sink)
        expected_diagrams = {
            item.get("blockId") for item in rendered.get("diagrams") or []
            if item.get("blockId")
        }
        if len(diagram_result.get("images") or []) != len(expected_diagrams):
            raise FeishuExportError("DIAGRAM_UNVERIFIED")
        document = output_dir / "document.md"
        with document.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(diagram_result["markdown"])
    except FeishuExportError:
        raise
    except Exception:
        raise FeishuExportError("ASSET_UNVERIFIED") from None

    package = Path(zip_path) if zip_path is not None else output_dir / "archive.zip"
    try:
        artifact = create_package(document, metadata_url, title, package)
    except Exception:
        raise FeishuExportError("PACKAGE_UNVERIFIED") from None
    return {"title": title, "package": artifact,
            "unsupported_blocks": rendered.get("unsupportedBlocks") or []}
