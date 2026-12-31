"""
Input sanitization utilities for Joidy API.

Prevents XSS, injection, and data corruption in user-supplied inputs.
"""

import re

import nh3

# Allowed HTML tags for markdown content (if markdown is rendered to HTML on backend, or just to strip HTML).
# Often markdown contains basic formatting.
ALLOWED_TAGS = [
    "a",
    "abbr",
    "acronym",
    "b",
    "blockquote",
    "code",
    "em",
    "i",
    "li",
    "ol",
    "strong",
    "ul",
    "p",
    "br",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "span",
    "div",
    "pre",
    "hr",
    "img",
]
ALLOWED_ATTRIBUTES = {
    "a": ["href", "title"],
    "abbr": ["title"],
    "acronym": ["title"],
    "img": ["src", "alt", "title"],
    "*": ["class"],
}

# Max lengths per field type
MAX_TITLE_LENGTH = 500
MAX_CONTENT_LENGTH = 500_000  # 500KB of text
MAX_TAG_LENGTH = 100
MAX_DESCRIPTION_LENGTH = 10_000


def sanitize_html(text: str) -> str:
    """Remove dangerous HTML constructs while preserving markdown using nh3
    (Rust ammonia bindings — the maintained bleach replacement, #2675)."""
    if not text:
        return text
    return nh3.clean(
        text,
        tags=set(ALLOWED_TAGS),
        attributes={tag: set(attrs) for tag, attrs in ALLOWED_ATTRIBUTES.items()},
        # bleach.clean(strip=True) parity: disallowed tags are stripped while
        # their text content is kept, comments are removed, and no rel
        # attribute is injected into links (nh3 defaults to
        # link_rel="noopener noreferrer").
        link_rel=None,
        strip_comments=True,
        # bleach's default protocol allowlist — ammonia's own default is
        # broader, so pin it explicitly to keep the same surface.
        url_schemes={"http", "https", "mailto"},
    )


def sanitize_title(title: str) -> str:
    """Sanitize and validate a title string."""
    title = title.strip()
    if not title:
        raise ValueError("Title cannot be empty")
    if len(title) > MAX_TITLE_LENGTH:
        raise ValueError(f"Title cannot exceed {MAX_TITLE_LENGTH} characters")
    return sanitize_html(title)


def sanitize_content(content: str) -> str:
    """Sanitize note/goal content — allows markdown but removes scripts."""
    if len(content) > MAX_CONTENT_LENGTH:
        content = content[:MAX_CONTENT_LENGTH]
    return sanitize_html(content)


def sanitize_tag(tag_name: str) -> str:
    """Sanitize and normalize a tag name."""
    tag_name = tag_name.strip().lower()
    # Only allow alphanumeric, hyphens, underscores, spaces
    tag_name = re.sub(r"[^\w\s\-]", "", tag_name, flags=re.UNICODE)
    if len(tag_name) > MAX_TAG_LENGTH:
        tag_name = tag_name[:MAX_TAG_LENGTH]
    # Reject tags that are bare 6-char hex color codes (e.g. "ef4444", "c8a96e") —
    # these are color values misused as tag names, not meaningful labels (#268).
    # Only 6-char codes are rejected; 3-char codes like "e2e" or "abc" are
    # legitimate short tags that happen to contain hex chars.
    if re.match(r"^[0-9a-f]{6}$", tag_name):
        return ""
    return tag_name


def sanitize_color(color: str) -> str:
    """Validate CSS hex color."""
    color = color.strip()
    # fullmatch (not match + $) so a trailing newline cannot sneak a
    # line break into vault frontmatter (#1319).
    if not re.fullmatch(r"#[0-9a-fA-F]{3,8}", color):
        return "#888888"  # Safe default
    return color


def sanitize_emoji(emoji: str) -> str:
    """Limit emoji field length; reject newlines — the value is written
    verbatim into vault frontmatter (#1319)."""
    if not emoji:
        return "🔴"
    if "\n" in emoji or "\r" in emoji:
        raise ValueError("Emoji must not contain newlines")
    return emoji[:20]


MAX_THEME_LENGTH = 20  # matches goals.theme String(20)


def sanitize_theme(theme: str) -> str:
    """Validate a goal display theme — a short single-line token.

    Written verbatim into vault frontmatter (``theme: <v>``), so any
    newline would inject extra frontmatter keys (#1319).
    """
    theme = theme.strip()
    if not theme:
        return "solid"
    if "\n" in theme or "\r" in theme:
        raise ValueError("Theme must not contain newlines")
    if len(theme) > MAX_THEME_LENGTH:
        raise ValueError(f"Theme cannot exceed {MAX_THEME_LENGTH} characters")
    return theme
