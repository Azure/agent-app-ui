"""Citation rendering shared by live chat and restored history."""

import copy
import logging
import os
import re
import urllib.parse
from datetime import datetime, timedelta
from typing import Any, Optional, Set

from gpt_rag_ui.clients.blob import BlobClient
from gpt_rag_ui.config.dependencies import get_config
from gpt_rag_ui.services.download_security import get_download_tokens, is_download_target_allowed, native_downloads_enabled
from gpt_rag_ui.util.constants import REFERENCE_REGEX
from gpt_rag_ui.telemetry.boundary_diagnostics import log_boundary_failure

logger = logging.getLogger("gpt_rag_ui.app")
config = get_config()
COPILOT_ENABLED = os.environ.get("CHAINLIT_COPILOT_ENABLED_EFFECTIVE", "").lower() == "true"
STORAGE_ACCOUNT_NAME = config.get("STORAGE_ACCOUNT_NAME", "", str)
IMAGE_EXTENSIONS = {"bmp", "jpeg", "jpg", "png", "tiff"}


def _normalize_container_name(container: Optional[str]) -> str:
    if not container:
        return ""
    return container.strip().strip("/")

DOCUMENTS_CONTAINER = _normalize_container_name(config.get("DOCUMENTS_STORAGE_CONTAINER", "", str))
IMAGES_CONTAINER = _normalize_container_name(config.get("DOCUMENTS_IMAGES_STORAGE_CONTAINER", "", str))
CONVERSATION_DOCUMENTS_CONTAINER = _normalize_container_name(
    config.get("CONVERSATION_DOCUMENTS_STORAGE_CONTAINER", "", str)
)
SHARED_DOWNLOAD_CONTAINERS = {
    _normalize_container_name(container)
    for container in (
        (os.environ.get("CITATION_SHARED_DOWNLOAD_CONTAINERS") or "").strip()
        or str(config.get("CITATION_SHARED_DOWNLOAD_CONTAINERS", "", str) or "")
    ).split(",")
    if _normalize_container_name(container)
}

def generate_blob_sas_url(
    container: str,
    blob_name: str,
    expiry_hours: int = 1,
) -> str:
    """Preserve the standalone direct-SAS citation behavior."""

    blob_url = (
        f"https://{STORAGE_ACCOUNT_NAME}.blob.core.windows.net/"
        f"{container}/{blob_name}"
    )
    blob_client = BlobClient(blob_url=blob_url)
    if not blob_client.exists():
        logger.info(
            "Blob not found: %s/%s - reference will be omitted",
            container,
            blob_name,
        )
        raise FileNotFoundError(f"Blob '{container}/{blob_name}' not found")

    from datetime import timezone

    expiry = datetime.now(timezone.utc) + timedelta(hours=expiry_hours)
    try:
        return blob_client.generate_sas_url(
            expiry=expiry,
            permissions="r",
        )
    except AttributeError:
        logger.warning(
            "SAS generation not supported, using direct blob URL for %s/%s",
            container,
            blob_name,
        )
        return blob_url

def _normalize_same_account_blob_href(href: str) -> Optional[str]:
    """Map an absolute URL that points at the solution's own storage account
    back to a container-relative path, so the regular citation resolution
    applies. Returns None when the URL is external or already signed."""
    if not STORAGE_ACCOUNT_NAME:
        return None

    split_href = urllib.parse.urlsplit(href)
    if split_href.scheme not in {"http", "https"}:
        return None

    host = split_href.netloc.split("@")[-1].split(":")[0].lower()
    if host != f"{STORAGE_ACCOUNT_NAME}.blob.core.windows.net".lower():
        return None
    if "sig=" in (split_href.query or "").lower():
        return None

    path = split_href.path.lstrip("/")
    if not path:
        return None

    fragment = f"#{split_href.fragment}" if split_href.fragment else ""
    return f"{path}{fragment}"

def _resolve_legacy_reference_href(raw_href: str) -> Optional[str]:
    href = (raw_href or "").strip()
    if not href:
        return None

    split_href = urllib.parse.urlsplit(href)
    if split_href.scheme or split_href.netloc:
        normalized = _normalize_same_account_blob_href(href)
        if normalized is None:
            return href
        href = normalized
        split_href = urllib.parse.urlsplit(href)
    if href.startswith("/api/download/") or href.startswith("api/download/"):
        return href

    path = urllib.parse.unquote(
        split_href.path.replace("\\", "/")
    ).lstrip("/")
    query = f"?{split_href.query}" if split_href.query else ""
    fragment = f"#{split_href.fragment}" if split_href.fragment else ""
    extension = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    container = DOCUMENTS_CONTAINER
    if extension in IMAGE_EXTENSIONS and IMAGES_CONTAINER:
        container = IMAGES_CONTAINER
    elif not container and IMAGES_CONTAINER:
        container = IMAGES_CONTAINER

    if (
        CONVERSATION_DOCUMENTS_CONTAINER
        and not (extension in IMAGE_EXTENSIONS and IMAGES_CONTAINER)
        and (
            path.startswith(f"{CONVERSATION_DOCUMENTS_CONTAINER}/")
            or path.startswith("conversations/")
        )
    ):
        if path.startswith(f"{CONVERSATION_DOCUMENTS_CONTAINER}/"):
            blob_name = path[len(CONVERSATION_DOCUMENTS_CONTAINER) + 1 :]
        else:
            blob_name = path
        container = CONVERSATION_DOCUMENTS_CONTAINER
    elif container and path.startswith(f"{container}/"):
        blob_name = path[len(container) + 1 :]
    else:
        blob_name = path

    if not blob_name:
        return None
    try:
        sas_url = generate_blob_sas_url(container, blob_name)
    except FileNotFoundError:
        logger.info(
            "Reference '%s' points to missing blob %s/%s",
            raw_href,
            container,
            blob_name,
        )
        return None
    except Exception:
        log_boundary_failure(
            logger,
            "Failed to build SAS URL for legacy reference; reference omitted",
            level=logging.WARNING,
        )
        return None

    if sas_url and (query or fragment):
        separator = "&" if "?" in sas_url else "?"
        return f"{sas_url}{separator}{query.lstrip('?')}{fragment}"
    return sas_url

def _resolve_secure_reference_href(
    raw_href: str,
    *,
    conversation_id: str,
    principal_id: str,
    copilot_session_id: str,
) -> Optional[str]:
    """Create an authenticated, session-bound absolute citation URL."""
    href = (raw_href or "").strip()
    if (
        not href
        or not conversation_id
        or not principal_id
        or not copilot_session_id
    ):
        return None

    split_href = urllib.parse.urlsplit(href)
    if split_href.scheme or split_href.netloc:
        normalized = _normalize_same_account_blob_href(href)
        if normalized is None:
            try:
                download_prefix = (
                    f"{get_download_tokens().public_url}/api/download/"
                )
            except RuntimeError:
                return None
            return href if href.startswith(download_prefix) else None
        href = normalized
        split_href = urllib.parse.urlsplit(href)

    if href.startswith("/api/download/") or href.startswith("api/download/"):
        return None

    path = urllib.parse.unquote(split_href.path.replace("\\", "/")).lstrip("/")
    fragment = f"#{split_href.fragment}" if split_href.fragment else ""
    if not path or any(part in {"", ".", ".."} for part in path.split("/")):
        return None

    extension = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    container = DOCUMENTS_CONTAINER
    if extension in IMAGE_EXTENSIONS and IMAGES_CONTAINER:
        container = IMAGES_CONTAINER
    elif not container and IMAGES_CONTAINER:
        container = IMAGES_CONTAINER

    blob_name: str
    # Per-conversation uploads (separate blob container), not used for image extensions.
    if (
        CONVERSATION_DOCUMENTS_CONTAINER
        and not (extension in IMAGE_EXTENSIONS and IMAGES_CONTAINER)
        and (
            path.startswith(f"{CONVERSATION_DOCUMENTS_CONTAINER}/")
            or path.startswith("conversations/")
        )
    ):
        if path.startswith(f"{CONVERSATION_DOCUMENTS_CONTAINER}/"):
            blob_name = path[len(CONVERSATION_DOCUMENTS_CONTAINER) + 1 :]
        else:
            blob_name = path
        container = CONVERSATION_DOCUMENTS_CONTAINER
    elif container:
        if path.startswith(f"{container}/"):
            blob_name = path[len(container)+1:]
        elif path:
            blob_name = path
        else:
            blob_name = ""
    else:
        blob_name = path

    if not blob_name:
        return None
    if not is_download_target_allowed(
        conversation_id=conversation_id,
        container=container,
        blob_name=blob_name,
        conversation_container=CONVERSATION_DOCUMENTS_CONTAINER,
        shared_containers=SHARED_DOWNLOAD_CONTAINERS,
    ):
        logger.warning(
            "Citation download omitted by container authorization policy: container=%s",
            container,
        )
        return None

    try:
        download_url = get_download_tokens().issue(
            principal_id=principal_id,
            session_id=copilot_session_id,
            conversation_id=conversation_id,
            container=container,
            blob_name=blob_name,
        )
    except (RuntimeError, ValueError):
        logger.warning(
            "Unable to issue an authenticated citation URL for '%s'",
            raw_href,
        )
        return None
    return f"{download_url}{fragment}"

def resolve_reference_href(
    raw_href: str,
    *,
    conversation_id: str = "",
    principal_id: str = "",
    copilot_session_id: str = "",
) -> Optional[str]:
    if native_downloads_enabled(config):
        return _resolve_native_reference_href(
            raw_href, conversation_id=conversation_id,
            principal_id=principal_id, copilot_session_id=copilot_session_id,
        )
    if not COPILOT_ENABLED or not copilot_session_id:
        return _resolve_legacy_reference_href(raw_href)
    return _resolve_secure_reference_href(
        raw_href,
        conversation_id=conversation_id,
        principal_id=principal_id,
        copilot_session_id=copilot_session_id,
    )


def _resolve_native_reference_href(
    raw_href: str, *, conversation_id: str, principal_id: str,
    copilot_session_id: str,
) -> Optional[str]:
    """A signed target selector, never a document entitlement or Blob SAS."""
    if not principal_id:
        return None
    try:
        manager = get_download_tokens()
        if not manager.native:
            return None
        parsed = urllib.parse.urlsplit((raw_href or "").strip())
        if parsed.query or parsed.username or parsed.password:
            return None
        session_id = copilot_session_id or "oauth"
        prefix = manager.public_url + "/api/download/"
        if raw_href.startswith(prefix):
            token = raw_href[len(prefix):].split("#", 1)[0]
            grant = manager.verify(token)
            if not grant or grant.principal_id != manager.identity_binding(principal_id):
                return None
            return manager.issue(
                principal_id=principal_id, session_id=session_id,
                conversation_id=grant.conversation_id,
                container=grant.container, blob_name=grant.blob_name,
            )
        if parsed.scheme or parsed.netloc:
            if parsed.scheme != "https" or parsed.netloc not in {
                f"{STORAGE_ACCOUNT_NAME}.blob.core.windows.net",
                f"{STORAGE_ACCOUNT_NAME}.dfs.core.windows.net",
            }:
                # External web sources remain browser links, not privileged
                # download targets; foreign Storage accounts are not accepted.
                if (
                    parsed.scheme == "https" and parsed.hostname
                    and not parsed.hostname.endswith((".blob.core.windows.net", ".dfs.core.windows.net"))
                ):
                    return raw_href
                return None
        path = urllib.parse.unquote(parsed.path).lstrip("/")
        if "\\" in path or "%" in path or any(p in {"", ".", ".."} for p in path.split("/")):
            return None
        container, _, blob = path.partition("/")
        if container == "conversations":
            container, blob = CONVERSATION_DOCUMENTS_CONTAINER, path
        if container not in {DOCUMENTS_CONTAINER, IMAGES_CONTAINER, CONVERSATION_DOCUMENTS_CONTAINER} or not container:
            return None
        if container == CONVERSATION_DOCUMENTS_CONTAINER and (
            not conversation_id or not blob.startswith(f"conversations/{conversation_id}/")
        ):
            return None
        return manager.issue(
            principal_id=principal_id, session_id=session_id,
            conversation_id=conversation_id, container=container, blob_name=blob,
        )
    except (RuntimeError, ValueError):
        return None

def replace_source_reference_links(
    text: str,
    references: Optional[Set[str]] = None,
    *,
    conversation_id: str = "",
    principal_id: str = "",
    copilot_session_id: str = "",
) -> str:
    """
    Replace source reference links in text. Links that point to non-existent blobs are completely removed.
    """
    def replacer(match):
        display_text = match.group(1)
        raw_href = match.group(2)
        # Resolve the original link into a signed blob URL when possible, otherwise drop it.
        resolved_href = resolve_reference_href(
            raw_href,
            conversation_id=conversation_id,
            principal_id=principal_id,
            copilot_session_id=copilot_session_id,
        )
        if resolved_href:
            if references is not None:
                references.add(resolved_href)
            if native_downloads_enabled(config):
                logger.debug("Resolved protected citation through the authenticated download route")
            else:
                logger.debug("Resolved reference '%s' -> '%s'", raw_href, resolved_href)
            return f"[{display_text}]({resolved_href})"
        if copilot_session_id or native_downloads_enabled(config):
            logger.debug(
                "Rendering citation '%s' without an unauthorized link",
                display_text,
            )
            return display_text
        logger.debug(
            "Omitting reference '[%s](%s)' - target not found",
            display_text,
            raw_href,
        )
        return ""

    return REFERENCE_REGEX.sub(replacer, text)

def format_hosted_citation_sources(
    citations: list[dict],
    references: Set[str],
    *,
    conversation_id: str,
    principal_id: str,
    copilot_session_id: str,
) -> str:
    """Render deduplicated hosted-agent citations as a Markdown "Sources"
    block, reused by both the classic and continuity-aware hosted-agent
    streaming branches."""
    citation_lines: list[str] = []
    seen_citations: set[tuple[str, str]] = set()
    for citation in citations:
        title = str(citation.get("title") or citation.get("citation_id") or "Source")
        url = str(citation.get("url") or "")
        citation_key = (title, url)
        if citation_key in seen_citations:
            continue
        seen_citations.add(citation_key)
        line = f"- [{title}]({url})" if url else f"- {title}"
        line = replace_source_reference_links(
            line,
            references,
            conversation_id=conversation_id,
            principal_id=principal_id,
            copilot_session_id=copilot_session_id,
        )
        if line.strip():
            citation_lines.append(line)
    if not citation_lines:
        return ""
    return "\n\n### Sources\n" + "\n".join(citation_lines)


# Inline source markers emitted by Foundry tools such as azure_ai_search, e.g. 【10:2†source】.
CITATION_MARKER = re.compile(r"【\d+(?::\d+)?†[^】]{1,64}】")
MAX_NATIVE_CITATION_ANNOTATIONS = 200
MAX_NATIVE_CITATION_SOURCES = 50
MAX_NATIVE_CITATION_TITLE = 300
_MAX_ANNOTATION_REGIONS = 16
_NATIVE_PROGRESS_TYPES = ("progress", "response.in_progress", "workflow_progress")
_NATIVE_CHILD_KEYS = ("output", "messages", "content", "contents", "items", "response", "data", "conversationHistory")
_NATIVE_CITATION_TYPES = ("citation", "url_citation")
_UNSAFE_BLOB_PATH = re.compile(r"[%\\?#\x00-\x1f\x7f-\x9f]")
_SEARCH_HOST_SUFFIXES = (".search.windows.net", ".search.azure.us", ".search.azure.cn")
_STORAGE_HOST = re.compile(r"\.(?:blob|dfs|file|queue|table|web)\.core\.", re.IGNORECASE)
# Every ASCII punctuation character may be backslash-escaped in CommonMark; escaping
# all of them also defeats GFM autolink literals (www., https://, e-mail).
_MARKDOWN_PUNCTUATION = re.compile(r"([!-/:-@\[-`{-~])")


def _safe_relative_blob_path(value: Any) -> Optional[str]:
    """Admit an untrusted blob path only as plain, relative segments."""
    if not isinstance(value, str) or not value or len(value) > 1024:
        return None
    if _UNSAFE_BLOB_PATH.search(value) or value.startswith("/") or "://" in value:
        return None
    if any(segment in {"", ".", ".."} for segment in value.split("/")):
        return None
    return value


def _native_citation_target(annotation: dict) -> Optional[str]:
    """Return an unresolved download target, never the Search service root."""
    properties = annotation.get("additional_properties")
    if isinstance(properties, dict) and properties.get("filepath") is not None:
        path = _safe_relative_blob_path(properties["filepath"])
        return f"{DOCUMENTS_CONTAINER}/{path}" if path and DOCUMENTS_CONTAINER else None
    url = annotation.get("url")
    if not isinstance(url, str) or not url.strip():
        return None
    url = url.strip()
    try:
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").lower()
    except ValueError:
        return None
    if parsed.query or parsed.username or parsed.password:
        return None
    if not parsed.scheme and not parsed.netloc:
        path = _safe_relative_blob_path(url)
        return path if path and "/" in path else None
    if parsed.scheme != "https" or not host or host.endswith(_SEARCH_HOST_SUFFIXES):
        return None
    if _STORAGE_HOST.search(host) and host not in {
        f"{STORAGE_ACCOUNT_NAME}.blob.core.windows.net".lower(),
        f"{STORAGE_ACCOUNT_NAME}.dfs.core.windows.net".lower(),
    }:
        return None
    return url


def _annotation_spans(annotation: dict) -> list[tuple[int, int]]:
    spans: list[tuple[Any, Any]] = []
    regions = annotation.get("annotated_regions")
    if isinstance(regions, list):
        spans = [
            (region.get("start_index"), region.get("end_index"))
            for region in regions[:_MAX_ANNOTATION_REGIONS]
            if isinstance(region, dict) and region.get("type") == "text_span"
        ]
    if not spans:
        spans = [(annotation.get("start_index"), annotation.get("end_index"))]
    return [(start, end) for start, end in spans if type(start) is int and type(end) is int]


def _citation_title(annotation: dict) -> str:
    title = annotation.get("title")
    title = " ".join(title.split()) if isinstance(title, str) else ""
    return title[:MAX_NATIVE_CITATION_TITLE] or "Source"


def rewrite_native_citations(
    value: Any,
    *,
    conversation_id: str = "",
    principal_id: str = "",
    copilot_session_id: str = "",
) -> tuple[Any, list[dict[str, Optional[str]]]]:
    """Replace annotated source markers in admitted assistant text with ``[N]``.

    Returns a rewritten copy of ``value`` and the numbered sources. Admitted
    annotations whose span does not point at a marker are still listed as
    sources (after the numbered ones) but never alter the text.
    """
    if not isinstance(value, (dict, list)):
        return value, []
    binding = {
        "conversation_id": conversation_id,
        "principal_id": principal_id,
        "copilot_session_id": copilot_session_id,
    }
    rewritten = copy.deepcopy(value)
    sources: list[dict[str, Optional[str]]] = []
    numbers: dict[tuple[str, str], int] = {}
    resolved: dict[str, Optional[str]] = {}
    unmatched: list[dict] = []
    budget = [MAX_NATIVE_CITATION_ANNOTATIONS]

    def number(annotation: dict) -> Optional[int]:
        title = _citation_title(annotation)
        target = _native_citation_target(annotation)
        href = None
        if target is not None:
            if target not in resolved:
                resolved[target] = resolve_reference_href(target, **binding)
            href = resolved[target]
        key = ("target", target) if href and target else ("title", title)
        if key not in numbers:
            if len(sources) >= MAX_NATIVE_CITATION_SOURCES:
                return None
            sources.append({"title": title, "href": href})
            numbers[key] = len(sources)
        return numbers[key]

    def rewrite_text(content: dict) -> None:
        text = content["text"]
        core = content.get("pythonCoreFields")
        carriers = (content, core.get("fields") if isinstance(core, dict) else None)
        annotations = [
            annotation
            for carrier in carriers if isinstance(carrier, dict)
            and isinstance(carrier.get("annotations"), list)
            for annotation in carrier["annotations"]
        ]
        spans: dict[tuple[int, int], dict] = {}
        for annotation in annotations:
            if budget[0] <= 0:
                break
            if not isinstance(annotation, dict) or annotation.get("type") not in _NATIVE_CITATION_TYPES:
                continue
            budget[0] -= 1
            matched = False
            for start, end in _annotation_spans(annotation):
                if 0 <= start < end <= len(text) and CITATION_MARKER.fullmatch(text, start, end):
                    spans.setdefault((start, end), annotation)
                    matched = True
            if not matched:
                unmatched.append(annotation)
        ordered = sorted(spans)
        rejected: set[tuple[int, int]] = set()
        for index, span in enumerate(ordered):
            for other in ordered[index + 1:]:
                if other[0] >= span[1]:
                    break
                rejected.update((span, other))
        unmatched.extend(spans[span] for span in ordered if span in rejected)
        replacements = [(span, number(spans[span])) for span in ordered if span not in rejected]
        for (start, end), source_number in reversed(replacements):
            if source_number is not None:
                text = f"{text[:start]}[{source_number}]{text[end:]}"
        content["text"] = text

    def walk(item: Any, admitted: bool) -> None:
        if isinstance(item, list):
            for child in item:
                walk(child, admitted)
            return
        if not isinstance(item, dict) or item.get("type") in _NATIVE_PROGRESS_TYPES:
            return
        if "role" in item:
            if item["role"] != "assistant":
                return
            admitted = item.get("type") in (None, "message")
        if (
            admitted
            and item.get("type", item.get("$type")) in ("text", "output_text")
            and isinstance(item.get("text"), str)
        ):
            rewrite_text(item)
        for key in _NATIVE_CHILD_KEYS:
            if key in item:
                walk(item[key], admitted)

    walk(rewritten, False)
    for annotation in unmatched:
        number(annotation)
    return rewritten, sources


def _markdown_href(href: str) -> str:
    return urllib.parse.quote(href, safe="/:?#&=+;,@!$'*~%")


def format_native_citation_sources(sources: list[dict[str, Optional[str]]]) -> str:
    """Render numbered sources; titles are inert text, links only resolved targets."""
    if not sources:
        return ""
    lines = []
    for source_number, source in enumerate(sources, start=1):
        title = _MARKDOWN_PUNCTUATION.sub(r"\\\1", str(source.get("title") or "Source"))
        href = source.get("href")
        lines.append(
            f"{source_number}. [{title}]({_markdown_href(href)})" if href
            else f"{source_number}. {title}"
        )
    return "\n\n### Sources\n" + "\n".join(lines)
