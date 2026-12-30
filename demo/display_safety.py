"""Keep saved user input and model-provided URLs out of active Markdown."""
import unicodedata
from urllib.parse import urlsplit


def plain_title(title):
    # Keep combining marks (including Indian vowel signs), not Markdown
    # delimiters, bidirectional control characters or inline image syntax.
    clean = "".join(c if c in ".,?-" or unicodedata.category(c)[0] in "LMN"
                    else " " for c in title)
    return " ".join(clean.split()) or "Conversation"


def citation_label(url):
    if not isinstance(url, str) or any(ord(c) < 33 or c == "\\" for c in url):
        return None
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname
                or parsed.netloc.lower() != parsed.hostname):
            return None
    except ValueError:
        return None
    if parsed.hostname in {"indiacode.gov.in", "www.indiacode.nic.in", "www.legislative.gov.in",
                           "www.indiacode.gov.in", "legislative.gov.in", "indiacode.nic.in"}:
        return "Government source · verify provision"
    if parsed.hostname in {"indiankanoon.org", "www.indiankanoon.org"}:
        return "Indian Kanoon · independent reference"
    return None
