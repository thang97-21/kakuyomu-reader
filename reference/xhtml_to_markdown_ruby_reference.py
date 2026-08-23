# Reference excerpt only — not a runnable module.
#
# Source: D:\MTLS\src\utility\librarian\xhtml_to_markdown.py, lines ~363-446
# (XHTMLToMarkdownConverter._convert_element, the branch handling `<ruby>`).
#
# Purpose: this is the base/reading-separation ALGORITHM to port into the
# Kakuyomu userscript's JS ruby normalizer (userscript/kakuyomu-sync.user.js).
# Port the walk logic against a browser DOM node (`ruby.childNodes`,
# `Node.TEXT_NODE` / `<rt>` / `<rb>` / `<rp>` children) instead of BeautifulSoup
# Tag/NavigableString objects — and emit `Base《Reading》` (Kakuyomu/Narou-style
# bracket convention, matching what translation_instruction.md's ruby rule expects)
# instead of this file's `Base{Reading}` (curly-brace convention, built for a
# different downstream consumer in the EPUB pipeline). Do not copy the
# delimiter — only the child-walk/base-vs-reading-collection approach.

def _convert_ruby_element(element, remove_ruby: bool):
    """
    Original context: called from _convert_element() when tag_name == 'ruby'.
    `element` is a BeautifulSoup Tag for a single <ruby>...</ruby> node.
    `self._get_text(...)` (not reproduced here) just returns an element's
    flattened inner text, skipping any NavigableString whose parent is <rt>.
    """
    if remove_ruby:
        return _get_text(element)  # base-only, ruby reading discarded

    # Preserve ruby in {reading} format
    # Collect ALL base characters and ALL readings, then output as Base{CombinedReading}
    # This handles patterns like: <ruby><span>真</span><rt>ま</rt><span>白</span><rt>しろ</rt></ruby>
    # Which should become: 真白{ましろ}
    all_base_chars = []
    all_readings = []

    for child in element.children:
        if isinstance(child, NavigableString):
            text = str(child).strip()
            if text:
                all_base_chars.append(text)
        elif isinstance(child, Tag):
            child_name = child.name.lower()
            if child_name == 'rt':
                # Collect reading
                reading = child.get_text().strip()
                if reading:
                    all_readings.append(reading)
            elif child_name == 'rp':
                # Ignore rp tags (parentheses for fallback)
                pass
            elif child_name == 'rb':
                # Explicit base container
                text = _get_text(child).strip()
                if text:
                    all_base_chars.append(text)
            elif child_name == 'rtc':
                # Complex ruby container, rare. Skip for now.
                pass
            else:
                # Other formatting tags (em, strong, span) inside ruby
                # Treat as part of the base text
                text = _get_text(child).strip()
                if text:
                    all_base_chars.append(text)

    # Output combined base with combined reading
    combined_base = "".join(all_base_chars)
    combined_reading = "".join(all_readings)

    if combined_base and combined_reading:
        return f"{combined_base}{{{combined_reading}}}"  # <-- port target: emit f"{combined_base}《{combined_reading}》" instead
    elif combined_base:
        # Base text without reading (shouldn't happen often)
        return combined_base
    return ""
