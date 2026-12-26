# -*- encoding: utf-8 -*-
"""
Check that an open-webui model can use its knowledge
----------------------------------------------------

open-webui mostly fails silently here: the model answers, without the
documents. Each condition needed for the knowledge to reach the model is
checked. Nothing is modified.
"""
from __future__ import annotations

from dataclasses import dataclass

from .owebuilib import OwebuiError, is_public

__author__ = 'bibi21000 aka Sébastien GALLET'
__email__ = 'bibi21000@gmail.com'


@dataclass
class Finding:
    level: str      # 'ok', 'warning' or 'error'
    message: str

    def __str__(self):
        return f'[{self.level.upper()}] {self.message}'


def has_errors(findings):
    return any(f.level == 'error' for f in findings)


class _Report(list):
    def ok(self, message):
        self.append(Finding('ok', message))

    def warning(self, message):
        self.append(Finding('warning', message))

    def error(self, message):
        self.append(Finding('error', message))


def find_knowledge(api, knowledge, report):
    """The knowledge base designated by an id or a name, or None."""
    try:
        found = api.api_know_get(knowledge)
    except OwebuiError as err:
        report.error(str(err))
        return None
    if found is not None:
        return found
    same_name = [k for k in api.api_know_list() if k.get('name') == knowledge]
    if not same_name:
        report.error(f'Knowledge {knowledge!r} does not exist (searched by id and by name)')
        return None
    if len(same_name) > 1:
        report.warning(f'{len(same_name)} knowledge bases are named {knowledge!r}: '
            f'{", ".join(k["id"] for k in same_name)}. Checking the first one.')
    return api.api_know_get(same_name[0]['id']) or same_name[0]


def _check_knowledge(api, knowledge, report):
    report.ok(f'Knowledge {knowledge.get("name")!r} exists (id {knowledge["id"]})')
    count = api.api_know_count_files(knowledge['id'])
    if count:
        report.ok(f'Knowledge contains {count} file(s)')
    else:
        report.error('Knowledge contains no file: upload documents first '
            '(osint_webui upload)')


def _check_base_model(api, model, available, report):
    base = model.get('base_model_id')
    if not base:
        return
    if base not in available:
        hint = f' Did you mean {base}:latest?' if f'{base}:latest' in available else ''
        report.error(f'Base model {base!r} is not available: the model cannot answer.{hint}')
        return
    report.ok(f'Base model {base!r} is available')
    if not is_public(model.get('access_grants')):
        return
    # a provider model without record is private to the admins
    try:
        record = api.api_model_get(base)
    except OwebuiError:
        record = None
    if record is None or not is_public(record.get('access_grants')):
        report.warning(f'Base model {base!r} is not public: non-admin users without access '
            'to it get "Model not found" (Admin Panel > Settings > Models)')


def _check_access(model, knowledge, report):
    grants = model.get('access_grants') or []
    know_grants = knowledge.get('access_grants')
    if know_grants is None:
        report.warning('Access rights of the knowledge are not visible to this user')
        return
    if is_public(know_grants):
        report.ok('Knowledge is readable by every user')
        return
    if is_public(grants):
        report.error('The model is public but the knowledge is private: except for its '
            'owner and the admins, users get answers WITHOUT the documents. Share the '
            'knowledge in open-webui, or run: osint_webui create-knowledge '
            f'--name {knowledge.get("name")} --share-knowledge (every user can then read it)')
        return
    readers = {(g.get('principal_type'), g.get('principal_id')) for g in know_grants}
    missing = sorted({(g.get('principal_type'), g.get('principal_id')) for g in grants} - readers)
    if missing:
        report.warning('These can use the model but not read the knowledge: '
            + ', '.join(f'{kind} {ident}' for kind, ident in missing))
    else:
        report.ok('Everyone allowed to use the model can read the knowledge')


def _check_model(api, model, knowledge, available, report):
    modelid = model['id']
    report.ok(f'Model {modelid!r} exists')
    if model.get('is_active', True):
        report.ok('Model is active')
    else:
        report.error('Model is disabled')
    _check_base_model(api, model, available, report)
    if not model.get('write_access', True):
        report.warning('This user may only read the model: its parameters are hidden, '
            'function_calling cannot be checked')
    else:
        mode = (model.get('params') or {}).get('function_calling')
        if mode == 'legacy':
            report.ok("function_calling is 'legacy': knowledge is added to the prompt")
        else:
            report.error(f"function_calling is {mode or 'unset (native)'!r}: the knowledge is "
                "not added to the prompt. Set it to 'legacy' in the model advanced parameters")

    meta = model.get('meta') or {}
    if (meta.get('capabilities') or {}).get('file_context') is False:
        report.error('Capability "File Context" is disabled: the knowledge is ignored')

    attached = meta.get('knowledge') or []
    if not attached:
        report.error('No knowledge is attached to the model')
        return
    if knowledge is not None:
        if not any(item.get('id') == knowledge['id'] for item in attached):
            report.error(f'Knowledge {knowledge.get("name")!r} is not attached to this model')
            return
        report.ok('The knowledge is attached to the model')

    for item in attached:
        if item.get('type') != 'collection':
            continue   # a single file or note attached by hand
        target = knowledge
        if knowledge is None or item.get('id') != knowledge['id']:
            if knowledge is not None:
                continue
            try:
                target = api.api_know_get(item.get('id'))
            except OwebuiError as err:
                report.error(str(err))
                continue
            if target is None:
                report.error(f'Attached knowledge {item.get("id")} does not exist any more')
                continue
            _check_knowledge(api, target, report)
        if not item.get('name'):
            report.warning('The attached knowledge has no name: the model editor shows an '
                'empty entry. Run create-knowledge again to fix it')
        _check_access(model, target, report)


def check_configuration(api, knowledge=None, model=None):
    """Check `model`, or every model using `knowledge` (id or name).

    Returns a list of Finding.
    """
    report = _Report()
    target = None
    if knowledge is not None:
        target = find_knowledge(api, knowledge, report)
        if target is None:
            return report
        _check_knowledge(api, target, report)

    available = api.api_available_models()
    if model is not None:
        ids = [model]
    elif target is not None:
        ids = [m['id'] for m in api.api_models(target['id'])['items']]
        if not ids:
            report.error('No model uses this knowledge')
    else:
        raise ValueError('a knowledge or a model is required')

    for modelid in ids:
        found = api.api_model_get(modelid)
        if found is None:
            report.error(f'Model {modelid!r} does not exist')
        else:
            _check_model(api, found, target, available, report)
    return report
