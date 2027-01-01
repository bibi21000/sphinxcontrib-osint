# -*- encoding: utf-8 -*-
"""
The base of the social networks plugins
---------------------------------------

For a platform ``foo``, provides the ``foopost``, ``fooprofile`` and
``foostory`` directives, their index, and their part of the reports, csv
exports and references.
"""
from __future__ import annotations

__author__ = 'bibi21000 aka Sébastien GALLET'
__email__ = 'bibi21000@gmail.com'

import os
from docutils import nodes
from docutils.parsers.rst import directives
from sphinx.errors import NoUri
from sphinx.locale import _, __
from sphinx.util import logging
from sphinx.util.nodes import nested_parse_with_titles

from .. import DirectiveSource, source_node, option_source, option_main, option_filters, yesno
from ..osintlib import BaseAdmonition, Index, OSIntCsv, OSIntOrg
from . import PluginDirective, SphinxDirective
from . import sociallib
from .socialapi import CONFIG

logger = logging.getLogger(__name__)

KINDS = ('post', 'profile', 'story')


def _plural(kind):
    return {'post': 'posts', 'profile': 'profiles', 'story': 'stories'}[kind]


def _visit(self, node):
    self.visit_admonition(node)


def _depart(self, node):
    self.depart_admonition(node)


def _filter(quest, items, orgs, cats, countries):
    """The keys of the items matching the filters"""
    if orgs:
        orgs = [o if o.startswith(f'{OSIntOrg.prefix}.') else f'{OSIntOrg.prefix}.{o}' for o in orgs]
    if cats:
        cats = quest.split_cats(cats)
    return [key for key, item in items.items()
        if (not orgs or any(org in item.orgs for org in orgs))
        and (not cats or any(cat in item.cats for cat in cats))
        and (not countries or item.country in countries)]


# The nodes : one class per platform and kind, as sphinx registers the
# visitors by class name. They are module attributes, to be picklable.
NODES = {}
for _platform in CONFIG:
    for _kind in KINDS:
        _name = f'{_platform}{_kind}_node'
        globals()[_name] = NODES[_platform, _kind] = type(_name,
            (nodes.Admonition, nodes.Element), {'__module__': __name__})


class SocialDirective(BaseAdmonition, SphinxDirective):
    """Common part of the social directives"""

    has_content = True
    required_arguments = 1
    final_argument_whitespace = False
    platform = None
    kind = None
    title = None

    def _admonition(self, ioptions, optlist):
        """The admonition node of the directive, or a system message"""
        if not self.options.get('class'):
            self.options['class'] = [f'admonition-{self.name_}']
        name = self.arguments[0]
        params = self.parse_options(optlist=optlist, docname=f'fake{self.name_}_{name}.rst')
        content = self.content
        self.content = params + self.content
        (node,) = super().run()
        if not isinstance(node, nodes.system_message):
            node.insert(0, nodes.title(text=f'{self.title} {_(self.kind.title())} {name} '))
            node['docname'] = self.env.docname
            node['osint_name'] = name
            self.add_name(node)
            self.set_source_info(node)
            node['ids'].append(f'{self.name_}--{name}')
            self.state.document.note_explicit_target(node)
        ioptions['content'] = content
        return node

    @property
    def name_(self):
        return f'{self.platform}{self.kind}'


class SocialItemDirective(SocialDirective):
    """A post or a profile, which can create its source"""

    def run(self):
        name = self.arguments[0]
        ioptions = self.copy_options()
        if 'label' not in self.options:
            logger.error(__(":label: not found"), location=(self.env.docname, self.lineno))
            self.options['label'] = ioptions['label'] = name
        label = ioptions['label']
        content = self.content
        node = self._admonition(ioptions, list(option_main.keys()))
        if isinstance(node, nodes.system_message):
            return [node]
        domain = self.env.get_domain('osint')
        getattr(domain, f'add_{self.name_}')(name, label, node, ioptions)
        ret = [node]

        if 'source' in ioptions:
            source_name = ioptions['source'] or name
            more_options = {'cats': ioptions['cats']} if 'cats' in ioptions else {}
            options = {k: v for k, v in ioptions.items() if k != 'content'} | {'content': content}
            source = source_node()
            source.document = self.state.document
            params = self.parse_options(
                optlist=list(option_main.keys()) + list(option_source.keys()),
                docname=f'{self.env.docname}_autosource_{name}.rst', more_options=more_options)
            nested_parse_with_titles(self.state, params, source, self.content_offset)
            DirectiveSource.new_node(self, source_name, label, source, options)
            domain.add_source(source_name, label, source, options)
            ret.append(source)
        return ret


class SocialStoryDirective(SocialDirective):
    """A story to publish"""

    def run(self):
        ioptions = self.copy_options()
        for option in ('embed-url', 'embed-image', 'embed-video'):
            if option in ioptions:
                ioptions[option.replace('-', '_')] = ioptions.pop(option)
        self.options['pager'] = 'pager' in self.options and self.options['pager'] != 'no'
        ioptions['pager'] = self.options['pager']
        # links are shortened (by a third party) only when asked
        ioptions['shortener'] = self.options.get('shortener') == 'yes'
        self.options['shortener'] = ioptions['shortener']
        node = self._admonition(ioptions, list(option_main.keys())
            + ['embed-url', 'embed-image', 'embed-video', 'parent', 'pager'])
        if isinstance(node, nodes.system_message):
            return [node]
        getattr(self.env.get_domain('osint'), f'add_{self.name_}')(self.arguments[0], None, node, ioptions)
        return [node]


class SocialPlugin(PluginDirective):
    """Base of the social plugins : subclasses give platform, title and name"""

    platform = None
    title = None

    @classmethod
    def item_class(cls, kind):
        return getattr(sociallib, f'OSInt{cls.platform.title()}{kind.title()}')

    @classmethod
    def config_values(cls):
        p = f'osint_{cls.platform}_'
        values = {
            'store': f'{cls.platform}_store', 'cache': f'{cls.platform}_cache',
            'swearwords': [], 'top_words': 20, 'toxicity_model': 'unitary/toxic-bert',
            'toxicity_threshold': 0.5, 'suspicious_cluster_size': 5,
            'suspicious_cluster_ratio': 0.02,
        }
        # credentials never invalidate the html build
        return [(f'{p}{key}', value, '') for key, value in (values | CONFIG[cls.platform]).items()]

    @classmethod
    def init(cls, env):
        if getattr(env.config, f'osint_{cls.platform}_enabled'):
            for key in ('store', 'cache'):
                os.makedirs(os.path.join(env.srcdir,
                    getattr(env.config, f'osint_{cls.platform}_{key}')), exist_ok=True)

    @classmethod
    def add_events(cls, app):
        for kind in KINDS:
            app.add_event(f'{cls.platform}{kind}-defined')

    @classmethod
    def add_nodes(cls, app):
        for kind in KINDS:
            visitors = (_visit, _depart)
            app.add_node(NODES[cls.platform, kind], html=visitors, latex=visitors,
                text=visitors, man=visitors, texinfo=visitors)

    @classmethod
    def Directives(cls):
        common = {'class': directives.class_option, 'cats': directives.unchanged}
        specs = {
            'post': (SocialItemDirective, common | {'source': directives.unchanged}
                | option_main | option_source),
            'profile': (SocialItemDirective, common | {'source': directives.unchanged,
                'account': directives.unchanged_required} | option_filters | option_main | option_source),
            'story': (SocialStoryDirective, common | {'caption': directives.unchanged,
                'parent': directives.unchanged, 'pager': directives.unchanged,
                'embed-url': directives.unchanged, 'embed-image': directives.unchanged,
                'embed-video': directives.unchanged, 'shortener': yesno} | option_filters),
        }
        return [type(f'Directive{cls.platform.title()}{kind.title()}', (base,), {
                'name': f'{cls.platform}{kind}', 'platform': cls.platform, 'kind': kind,
                'title': cls.title, 'node_class': NODES[cls.platform, kind], 'option_spec': spec})
            for kind, (base, spec) in specs.items()]

    @classmethod
    def Indexes(cls):
        platform = cls.platform

        def get_datas(self):
            return sorted(getattr(self.domain, f'get_entries_{platform}s')(), key=lambda d: d[1])

        return [type(f'Index{platform.title()}', (Index,), {'name': platform,
            'localname': f'{cls.title} Index', 'shortname': cls.title, 'get_datas': get_datas})]

    def _items(self, quest, osinttyp):
        for kind in KINDS:
            if osinttyp == f'{self.platform}{kind}':
                return getattr(quest, f'{self.platform}{_plural(kind)}')
        return None

    def process_xref(self, env, osinttyp, target):
        items = self._items(env.domains['osint'].quest, osinttyp)
        return None if items is None else items[target]

    def process_link(self, xref, env, osinttyp, target):
        items = self._items(env.domains['osint'].quest, osinttyp)
        return None if items is None else xref.get_text(env, items[target])

    @classmethod
    def extend_domain(cls, domain):
        platform = cls.platform

        def get_entries(domain, orgs=None, idents=None, cats=None, countries=None, related=False):
            if related is True:
                return []
            ret = []
            for kind in KINDS:
                plural = _plural(kind)
                for key in getattr(domain.quest, f'get_{platform}{plural}')(
                        orgs=orgs, idents=idents, cats=cats, countries=countries):
                    try:
                        ret.append(getattr(domain.quest, f'{platform}{plural}')[key].idx_entry)
                    except Exception as e:
                        logger.warning(__("Can't get entry %s : %s"), key, str(e))
            return ret
        setattr(domain, f'get_entries_{platform}s', get_entries)

        def adder(kind):
            prefix = f'{platform}{kind}'

            def add(domain, signature, label, node, options):
                name = f'{prefix}.{signature}'
                entry = (name, signature, prefix, domain.env.docname, f'{prefix}--{signature}', 0)
                options = {k: v for k, v in options.items() if k != 'label'}
                if label is not None:
                    options['label'] = label
                try:
                    getattr(domain.quest, f'add_{prefix}')(name, idx_entry=entry,
                        docname=node['docname'], **options)
                except Exception as e:
                    logger.warning(__("Can't add %s %s(%s) : %s"), prefix, node['osint_name'],
                        node['docname'], str(e), location=node)
            return add

        for kind in KINDS:
            setattr(domain, f'add_{platform}{kind}', adder(kind))

        def resolve_xref(domain, env, osinttyp, target):
            quest = env.get_domain('osint').quest
            items = cls()._items(quest, osinttyp) or {}
            item = items.get(f'{osinttyp}.{target}', items.get(target))
            if item is None or item.idx_entry is None:
                return []
            return [(item.idx_entry[3], item.idx_entry[4])]
        setattr(domain, f'resolve_xref_{platform}', resolve_xref)

    @classmethod
    def extend_quest(cls, quest):
        platform = cls.platform

        def define(kind):
            plural = _plural(kind)
            attr = f'_{platform}{plural}'
            item_class = cls.item_class(kind)

            def items(quest):
                if getattr(quest, attr) is None:
                    setattr(quest, attr, {})
                return getattr(quest, attr)

            def add(quest, name, label=None, **kwargs):
                args = (name,) if kind == 'story' else (name, label)
                item = item_class(*args, quest=quest, **kwargs)
                getattr(quest, f'{platform}{plural}')[item.name] = item

            def get(quest, orgs=None, idents=None, cats=None, countries=None):
                return _filter(quest, getattr(quest, f'{platform}{plural}'), orgs, cats, countries)

            setattr(quest, attr, None)
            setattr(quest, f'{platform}{plural}', property(items))
            setattr(quest, f'add_{platform}{kind}', add)
            setattr(quest, f'get_{platform}{plural}', get)

        for kind in KINDS:
            define(kind)

    @classmethod
    def extend_processor(cls, processor):
        platform = cls.platform
        title = cls.title
        plugin = cls

        def all_items(processor, **filters):
            """(kind, items dict, key) of all the items matching the filters"""
            quest = processor.domain.quest
            for kind in KINDS:
                plural = _plural(kind)
                items = getattr(quest, f'{platform}{plural}')
                for key in getattr(quest, f'get_{platform}{plural}')(**filters):
                    yield kind, items, key

        def make_links(processor, docname):
            for kind in KINDS:
                processor.make_links(docname, plugin.item_class(kind),
                    getattr(processor.domain.quest, f'{platform}{_plural(kind)}'))

        def anchor_link(processor, docname, anchor, text):
            reference = nodes.reference('', '', nodes.Text(text), internal=True)
            try:
                reference['refuri'] = processor.builder.get_relative_uri(docname, docname) + f'#{anchor}'
            except NoUri:
                pass
            return reference

        def report_head(processor, doctree, docname, node):
            return anchor_link(processor, docname, f"report-{node['osint_name']}-{platform}", title)

        def report_table(processor, doctree, docname, table_node):
            report_name = f"report.{table_node['osint_name']}"
            report = processor.domain.quest.reports.get(report_name)
            rows = []
            if report is None:
                logger.error(__("Unknown report %s"), table_node['osint_name'])
            else:
                rows = list(all_items(processor, orgs=report.orgs, idents=report.idents,
                    cats=report.cats, countries=report.countries))

            table = nodes.table()
            tgroup = nodes.tgroup(cols=3)
            table += tgroup
            for width in (40, 100, 50):
                tgroup += nodes.colspec(colwidth=width)
            thead = nodes.thead()
            tgroup += thead
            para = nodes.paragraph('', f'{title} - {len(rows)}  (')
            para += anchor_link(processor, docname, f"report--{table_node['osint_name']}", 'top')
            para += nodes.Text(')')
            para += nodes.target('', '', ids=[f"report-{table_node['osint_name']}-{platform}"])
            row = nodes.row()
            thead += row
            row += nodes.entry('', para, morecols=2, align='center')
            row = nodes.row()
            thead += row
            for header in ('Name', 'Description', 'Type'):
                row += nodes.entry('', nodes.paragraph('', header))
            tbody = nodes.tbody()
            tgroup += tbody

            for kind, items, key in rows:
                try:
                    item = items[key]
                    para = nodes.paragraph()
                    para += nodes.target('', '', ids=[f"{table_node['osint_name']}-{item.name}"])
                    para += item.ref_entry if item.ref_entry is not None else nodes.Text(item.slabel)
                    report.add_link(docname, key,
                        processor.make_link(docname, items, key, table_node['osint_name']))
                    row = nodes.row()
                    for entry in (para, nodes.paragraph('', item.sdescription), nodes.paragraph('', kind)):
                        row += nodes.entry('', entry)
                    tbody += row
                except Exception:
                    logger.exception(__("Exception"))
            return table

        def process(processor, doctree, docname, domain):
            """Nothing to change in the documents"""

        def csv_item(processor, node, docname, bullet_list):
            ocsv = processor.domain.quest.csvs[f'{OSIntCsv.prefix}.{node["osint_name"]}']
            path = os.path.join(ocsv.csv_store, f'{node["osint_name"]}_{platform}.csv')
            header = ['name', 'label', 'description', 'content', 'cats', 'country', 'type', 'url']
            with open(path, 'w', encoding='utf-8', newline='') as csvfile:
                writer = plugin._imp_csv.writer(csvfile, quoting=plugin._imp_csv.QUOTE_ALL)
                writer.writerow(header + (['json'] if ocsv.with_json else []))
                for kind, items, key in all_items(processor, orgs=ocsv.orgs,
                        cats=ocsv.cats, countries=ocsv.countries):
                    item = items[key]
                    data = {'name': item.name, 'label': item.label, 'description': item.description,
                        'content': list(item.content), 'cats': item.cats, 'country': item.country,
                        'type': kind, 'url': getattr(item, 'url', None)}
                    row = [data[h] for h in header]
                    row[3], row[4] = '\n'.join(data['content']), ','.join(data['cats'])
                    if ocsv.with_json:
                        row.append(plugin._imp_json.dumps(data, ensure_ascii=False))
                    writer.writerow(row)
            processor.csv_item(docname, bullet_list, title, path)
            return path

        for funcname, func in (('make_links', make_links), ('report_head', report_head),
                ('report_table', report_table), ('process', process), ('csv_item', csv_item)):
            setattr(processor, f'{funcname}_{platform}', func)
