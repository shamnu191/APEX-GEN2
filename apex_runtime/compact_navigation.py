"""Compose the shared module Back action into server-rendered Aurora controls.

The existing modules include native and progressively enhanced register layouts.
This small HTML composition pass changes only their navigation placement: it
keeps every source control, form and script byte-for-byte and does no I/O. The
existing section controller adopts the pre-rendered rail rather than moving a
standalone Back button after the page has appeared.
"""
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser
import json
import re
from urllib.parse import urlsplit

from markupsafe import Markup


VOID = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'))
EXCLUDED = frozenset(('dialog', 'template'))
TOOLBARS = frozenset(('toolbar-actions', 'hero-actions', 'iv-toolbar', 'wf-actions',
    'ar-heading-actions', 'operations-hero-actions', 'rr-actions', 'aa-topline',
    'page-actions', 'header-actions', 'settings-actions', 'ops-fullscreen-topbar'))
HEADINGS = frozenset(('hero-strip', 'panel-head', 'page-header', 'wf-top', 'osh-top',
    'aa-hub-heading', 'aa-heading', 'ar-heading', 'iv-heading', 'rr-head', 'page-heading'))


@dataclass
class Element:
    tag: str
    attrs: dict
    start: int
    opening_end: int
    parent: object = None
    closing_start: int = 0
    end: int = 0
    children: list = field(default_factory=list)

    @property
    def classes(self):
        return frozenset((self.attrs.get('class') or '').split())

    def ancestors(self):
        current = self.parent
        while current is not None:
            yield current
            current = current.parent


class ContentTree(HTMLParser):
    def __init__(self, content):
        super().__init__(convert_charrefs=False)
        self.content = content
        self.lines = [0]
        self.lines.extend(m.end() for m in re.finditer('\n', content))
        self.elements = []
        self.stack = []
        self.feed(content)
        self.close()

    def source_offset(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        start = self.source_offset()
        node = Element(tag, dict(attrs), start, start + len(self.get_starttag_text()),
                       self.stack[-1] if self.stack else None)
        if node.parent:
            node.parent.children.append(node)
        self.elements.append(node)
        if tag in VOID:
            node.end = node.closing_start = node.opening_end
        else:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            node = self.stack.pop()
            node.end = node.closing_start = node.opening_end

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index].tag == tag:
                node = self.stack[index]
                node.closing_start = self.source_offset()
                node.end = self.content.find('>', node.closing_start) + 1
                del self.stack[index:]
                return

    def eligible(self, node):
        return not any(parent.tag in EXCLUDED or 'erp-modal' in parent.classes or
                       'ar-detail' in parent.classes or 'aw-detail' in parent.classes
                       for parent in (node, *node.ancestors()))


def _matches(node, selector):
    """The simple descendant selectors already used by Aurora's table registry."""
    terms = re.findall(r'(?:\[[^\]]*\]|[^\s])+', selector.strip())
    def simple(element, token):
        # Registry table keys contain dots (e.g. "inventory.summary"). They
        # are attribute values, not CSS class names on the source table.
        structural = re.sub(r'\[[^\]]*\]', '', token)
        tag = re.match(r'^[a-zA-Z][a-zA-Z0-9_-]*', structural)
        if tag and element.tag != tag.group(0):
            return False
        identity = re.search(r'#([\w-]+)', structural)
        if identity and element.attrs.get('id') != identity.group(1):
            return False
        for value in re.findall(r'\.([\w-]+)', structural):
            if value not in element.classes:
                return False
        for name, value in re.findall(r'\[([\w-]+)=[\"\x27]?([^\]\"\x27]+)[\"\x27]?\]', token):
            if element.attrs.get(name) != value:
                return False
        return True
    if not terms or not simple(node, terms[-1]):
        return False
    parents = iter(node.ancestors())
    return all(any(simple(parent, term) for parent in parents) for term in reversed(terms[:-1]))


def compact_page_content(content, navigation, markup, section_configuration=None):
    """Return identical page content with one authorized shared Back component."""
    text = str(content)
    nav = str(markup).strip()
    if not navigation or not nav or not text.strip():
        return Markup(text)
    tree = ContentTree(text)
    nodes = [node for node in tree.elements if tree.eligible(node)]
    # These editors already own their dirty-state confirmation and draft
    # handling. Give the parent action the same hooks as their local exit
    # links, so it participates without adding another navigation handler.
    exit_hooks = ('data-ops-entry-back', 'data-booking-back', 'data-delivery-exit')
    hooks = [name for name in exit_hooks if any(name in node.attrs for node in nodes)]
    if hooks:
        nav = nav.replace('id="apexPageBack"', 'id="apexPageBack" ' + ' '.join(hooks), 1)
    edits = []
    removed = []

    # Remove only duplicated module-hub navigation. Workflow Cancel/Back-to-list
    # links and their unsaved-change handlers remain their original controls.
    destination = urlsplit(navigation['back_url'])
    # A formerly multi-page hub may now redirect straight back here. Remove
    # its obsolete Back action while keeping record-specific return controls.
    redirected_hub = (urlsplit(navigation['hub_url']).path
                      if navigation.get('single') and navigation.get('hub_url') else None)
    for node in nodes:
        if node.tag != 'a' or not node.end:
            continue
        label = unescape(re.sub(r'<[^>]*>', '', text[node.opening_end:node.closing_start])).strip()
        target = urlsplit(node.attrs.get('href') or '')
        if re.search(r'\bBack\s+to\b|\bModules\b', label, re.I) and target.path in (destination.path, redirected_hub):
            if target.path == redirected_hub and not target.netloc:
                from urllib.parse import parse_qs
                params = parse_qs(target.query)
                if set(params) <= {"workspace"} and params.get("workspace", [navigation["workspace"]]) == [navigation["workspace"]]:
                    removed.append(node)
                continue
            if target.query != destination.query:
                # Workspace query parameters may be omitted for the same local
                # parent hub. A different explicit workspace is never combined.
                from urllib.parse import parse_qs
                a, b = parse_qs(target.query), parse_qs(destination.query)
                if any(a.get(key) and a.get(key) != b.get(key) for key in a):
                    continue
            removed.append(node)
    removed_ids = {id(node) for node in removed}
    for node in list(removed):
        parent = node.parent
        if parent and (parent.tag == 'nav' or parent.classes & {'aa-topline', 'page-return-nav', 'ar-detail-nav', 'internal-detail-nav'}):
            remaining = [child for child in parent.children if id(child) not in removed_ids]
            outside = text[parent.opening_end:parent.closing_start]
            for child in parent.children:
                outside = outside.replace(text[child.start:child.end], '')
            if not remaining and not outside.strip():
                removed_ids.add(id(parent))
                removed.append(parent)
    def available(node):
        return id(node) not in removed_ids and not any(id(parent) in removed_ids for parent in node.ancestors())
    for node in removed:
        if not any(id(parent) in removed_ids for parent in node.ancestors()):
            edits.append((node.start, node.end, ''))
    nodes = [node for node in nodes if available(node)]

    rail = next((node for node in nodes if node.classes & {'iv-tools-bar', 'apex-section-controls'}), None)
    if rail:
        edits.append((rail.opening_end, rail.opening_end, nav))
    else:
        strip = ('<section id="apexModuleControlStrip" class="apex-section-strip" '
                 'data-compact-section-rail aria-label="Module controls">'
                 '<div class="apex-section-controls">' + nav + '</div>'
                 '<div class="apex-section-panels"></div></section>')
        source = None
        if section_configuration:
            config_node = next((node for node in nodes if node.tag == 'script' and 'data-ar-config' in node.attrs), None)
            if config_node:
                try:
                    selector = json.loads(text[config_node.opening_end:config_node.closing_start]).get('table')
                except (TypeError, ValueError):
                    selector = None
                table = next((node for node in nodes if node.tag == 'table' and selector and _matches(node, selector)), None)
                if table:
                    source = next((parent for parent in table.ancestors() if 'panel' in parent.classes), None)
            if source and source.end:
                edits.append((source.start, source.start,
                    '<div id="apexCompactWorkspace" class="ar-workspace" data-compact-workspace>' + strip))
                edits.append((source.end, source.end, '</div>'))
            else:
                workspace = next((node for node in nodes if node.classes & {'aurora-workspace', 'ar-workspace'}), None)
                if workspace:
                    edits.append((workspace.opening_end, workspace.opening_end, strip))
                else:
                    anchor = next((node for node in nodes if node.classes & {'aw-stats', 'wf-stats', 'osh-summary', 'osh-metrics', 'summary-strip', 'aa-metrics', 'inventory-summary-grid', 'status-summary'}
                                   or node.tag == 'form' and ((node.attrs.get('method') or '').lower() == 'get' or node.classes & {'osh-filters', 'wf-fields'})), None)
                    if anchor:
                        edits.append((anchor.start, anchor.start, strip))
                    else:
                        section_configuration = None
        if not section_configuration:
            toolbar = next((node for node in nodes if node.classes & TOOLBARS), None)
            heading = next((node for node in nodes if node.classes & HEADINGS or
                            node.tag == 'header' and 'data-page-info-part' in node.attrs), None)
            host = toolbar or heading
            if host:
                # The marker keeps only navigation available when Page Info
                # hides an otherwise suitable existing page toolbar/header.
                edits.append((host.opening_end - 1, host.opening_end - 1, ' data-compact-nav-host'))
                for parent in host.ancestors():
                    if parent.classes & HEADINGS or 'data-page-info-part' in parent.attrs:
                        edits.append((parent.opening_end - 1, parent.opening_end - 1, ' data-compact-nav-host'))
                edits.append((host.opening_end, host.opening_end, nav))
            else:
                # Plain settings/forms have no expandable sections. Place Back
                # in their existing first heading, without adding a new row.
                heading = next((node for node in nodes if node.tag in ('h1', 'h2', 'h3')), None)
                if heading:
                    edits.append((heading.opening_end - 1, heading.opening_end - 1, ' data-compact-nav-host'))
                    for parent in heading.ancestors():
                        if parent.classes & HEADINGS or 'data-page-info-part' in parent.attrs:
                            edits.append((parent.opening_end - 1, parent.opening_end - 1, ' data-compact-nav-host'))
                    # A heading accepts phrasing content, so preserve the same
                    # accessible navigation landmark through a span here.
                    inline_nav = nav.replace('<nav ', '<span role="navigation" ', 1).replace('</nav>', '</span>')
                    edits.append((heading.opening_end, heading.opening_end, inline_nav))
                else:
                    return Markup(text)
    for start, end, replacement in sorted(edits, key=lambda item: (item[0], item[1]), reverse=True):
        text = text[:start] + replacement + text[end:]
    return Markup(text)
