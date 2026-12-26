# -*- encoding: utf-8 -*-
"""Faux Open WebUI en mémoire, branché à la place de ``requests.Session``.

Les règles reproduites ont été observées sur un serveur Open WebUI 0.14.3 :

* créer un modèle dont l'id existe déjà est refusé (401) ;
* un ``base_model_id`` inconnu est accepté à la création, mais le modèle
  répond ensuite « Model not found » ;
* un modèle créé par l'API n'est utilisable qu'après ``GET /api/models`` ;
* la connaissance d'un modèle n'est ajoutée au prompt que si
  ``function_calling`` vaut ``legacy``, si la capacité ``file_context``
  n'est pas désactivée et si l'utilisateur peut lire la connaissance ;
* ``access_control`` est ignoré : une connaissance est créée privée ;
* sans ``access_grants``, la mise à jour d'un modèle conserve les droits.
"""
from __future__ import annotations

import copy
import json

PUBLIC = [{'principal_type': 'user', 'principal_id': '*', 'permission': 'read'}]
NOT_FOUND = "We could not find what you're looking for :/"
TAKEN = 'Uh-oh! This model id is already registered.'


class Response:
    def __init__(self, status=200, data=None, text=None):
        self.status_code = status
        self._data = data
        self.text = text if text is not None else json.dumps(data)

    def json(self):
        if self._data is None:
            raise ValueError('no JSON')
        return copy.deepcopy(self._data)

    def iter_lines(self):
        return iter(self.text.encode().split(b'\n'))

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def error(status, detail):
    return Response(status, {'detail': detail})


class FakeOpenWebUI:
    """État du serveur. Les clés d'API sont les clés de ``users``."""

    page_size = 2

    def __init__(self):
        self.users = {
            'admin-key': {'id': 'u-admin', 'role': 'admin'},
            'bob-key': {'id': 'u-bob', 'role': 'user'},
        }
        self.base_models = ['mistral:latest']
        self.base_grants = {'mistral:latest': PUBLIC}
        self.models = {}
        self.loaded = set()
        self.knowledge = {}
        self.files = {}
        self.calls = []
        #: ``{(méthode, chemin): Response ou exception}`` pour forcer une erreur
        self.failures = {}
        self.may_share = True
        self.user_status = True
        self.file_status = 'completed'
        self._next = 0

    def new_id(self, prefix):
        self._next += 1
        return f'{prefix}{self._next}'

    # -- préparation d'un test ------------------------------------------

    def add_knowledge(self, name, files=1, public=False, owner='u-admin'):
        kid = self.new_id('k')
        self.knowledge[kid] = {'id': kid, 'name': name, 'description': name,
            'user_id': owner, 'access_grants': list(PUBLIC) if public else []}
        for i in range(files):
            self.add_file(f'{name}-{i}.txt', b'x', knowledge=kid, owner=owner)
        return kid

    def add_file(self, filename, content, knowledge=None, owner='u-admin', data=None):
        fid = self.new_id('f')
        meta = {'data': data or {}}
        if knowledge:
            meta['collection_name'] = knowledge
        self.files[fid] = {'id': fid, 'filename': filename, 'user_id': owner,
            'content': content, 'meta': meta}
        return fid

    def files_of(self, kid):
        return [f for f in self.files.values() if f['meta'].get('collection_name') == kid]

    def public_file(self, f):
        return {k: v for k, v in f.items() if k != 'content'}

    # -- aiguillage -----------------------------------------------------

    def can(self, user, obj, write=False):
        if user['role'] == 'admin' or obj.get('user_id') == user['id']:
            return True
        return not write and any(g['principal_id'] in ('*', user['id'])
            for g in obj.get('access_grants') or [])

    def page(self, items, params):
        page = int(params.get('page', 1))
        start = (page - 1) * self.page_size
        return Response(200, {'items': items[start:start + self.page_size], 'total': len(items)})

    def request(self, method, path, key, params=(), body=None, files=None, data=None):
        params = dict(params or [])
        self.calls.append((method, path))
        failure = self.failures.get((method, path))
        if failure is not None:
            if isinstance(failure, BaseException):
                raise failure
            return failure
        user = self.users.get(key)
        if path == '/_app/version.json':
            return Response(200, {'version': '0.14.3'})
        if user is None:
            return error(401, '401 Unauthorized')
        if path == '/ollama/':
            return Response(200, {'status': True})
        if path == '/api/v1/users/user/status':
            if not self.user_status:
                return error(403, 'disabled')
            return Response(200, {'id': user['id']})
        if path == '/api/models':
            self.loaded = set(self.models)
            ids = [m for m in self.base_models
                if user['role'] == 'admin' or self.base_grants.get(m)]
            ids += [m['id'] for m in self.models.values() if self.can(user, m)]
            return Response(200, {'data': [{'id': i} for i in ids]})
        if path == '/api/chat/completions':
            return self.chat(user, body)
        if path.startswith('/api/v1/models/'):
            return self.route_models(method, path[len('/api/v1/models/'):], user, params, body)
        if path.startswith('/api/v1/knowledge/'):
            return self.route_knowledge(method, path[len('/api/v1/knowledge/'):], user, params, body)
        if path.startswith('/api/v1/files/'):
            return self.route_files(method, path[len('/api/v1/files/'):], user, params, files, data)
        return error(404, NOT_FOUND)

    def view(self, user, obj):
        ret = {**obj, 'write_access': self.can(user, obj, write=True)}
        if not ret['write_access'] and 'params' in ret:
            ret['params'] = {}
        return ret

    def route_models(self, method, path, user, params, body):
        if path == 'list':
            return self.page([m for m in self.models.values() if self.can(user, m)], params)
        if path == 'create':
            if body['id'] in self.models:
                return error(401, TAKEN)
            model = {'is_active': True, 'access_grants': [], **body, 'user_id': user['id']}
            self.models[body['id']] = model
            return Response(200, model)
        if path == 'model':
            modelid = params['id']
            if modelid in self.models:
                model = self.models[modelid]
                if not self.can(user, model):
                    return error(401, '401 Unauthorized')
                return Response(200, self.view(user, model))
            if self.base_grants.get(modelid):
                return Response(200, self.view(user, {'id': modelid, 'user_id': 'u-admin',
                    'access_grants': self.base_grants[modelid]}))
            return error(404, NOT_FOUND)
        if path == 'model/update':
            model = self.models.get(body['id'])
            if model is None:
                return error(401, NOT_FOUND)
            model.update(body)
            return Response(200, model)
        return error(404, NOT_FOUND)

    def route_knowledge(self, method, path, user, params, body):
        if path == '':
            return self.page([k for k in self.knowledge.values() if self.can(user, k)], params)
        if path == 'create':
            kid = self.new_id('k')
            self.knowledge[kid] = {'id': kid, 'name': body['name'],
                'description': body['description'], 'user_id': user['id'],
                'access_grants': list(body.get('access_grants') or [])}
            return Response(200, self.knowledge[kid])
        kid, _, action = path.partition('/')
        know = self.knowledge.get(kid)
        if know is None:
            return error(404, NOT_FOUND)
        if not self.can(user, know, write=method == 'POST'):
            return error(401, '401 Unauthorized')
        if action == '':
            return Response(200, self.view(user, know))
        if action == 'access/update':
            know['access_grants'] = [g for g in body['access_grants']
                if self.may_share or g['principal_id'] != '*']
            return Response(200, know)
        if action == 'files':
            return self.page([self.public_file(f) for f in self.files_of(kid)], params)
        if action == 'file/add':
            f = self.files.get(body['file_id'])
            if f is None:
                return error(400, NOT_FOUND)
            if any(o['content'] == f['content'] for o in self.files_of(kid) if o is not f):
                return error(400, 'Duplicate content detected.')
            f['meta']['collection_name'] = kid
            return Response(200, know)
        if action == 'file/remove':
            f = self.files.get(body['file_id'])
            if f is None:
                return error(404, NOT_FOUND)
            f['meta'].pop('collection_name', None)
            if body.get('delete_file'):
                del self.files[f['id']]
            return Response(200, know)
        if action == 'file/update':
            return Response(200, know)
        if action == 'files/batch/add':
            for item in body:
                self.files[item['file_id']]['meta']['collection_name'] = kid
            return Response(200, know)
        return error(404, NOT_FOUND)

    def route_files(self, method, path, user, params, files, data):
        mine = lambda f: user['role'] == 'admin' or f['user_id'] == user['id']
        if path == '' and method == 'GET':
            return self.page([self.public_file(f) for f in self.files.values() if mine(f)], params)
        if path == '' and method == 'POST':
            name, content, _mime = files['file']
            content = content if isinstance(content, bytes) else content.read()
            content = content.encode() if isinstance(content, str) else content
            meta = json.loads(data['metadata']) if data else {}
            fid = self.add_file(name, content, owner=user['id'], data=meta)
            return Response(200, self.public_file(self.files[fid]))
        if path == 'all' and method == 'DELETE':
            self.files.clear()
            return Response(200, {'message': 'ok'})
        if path == 'search':
            found = [self.public_file(f) for f in self.files.values()
                if params['filename'].strip('*') in f['filename']]
            found = found[params['skip']:params['skip'] + params['limit']]
            return Response(200, found) if found else error(404, 'No files found')
        fid, _, action = path.partition('/')
        fid, _, query = fid.partition('?')
        f = self.files.get(fid)
        if f is None:
            return error(404, NOT_FOUND)
        if action.startswith('process/status'):
            if 'stream=true' in action:
                return Response(200, {}, text=': ping\ndata: {"status": "pending"}\n'
                    f'data: {{"status": "{self.file_status}"}}\n')
            return Response(200, {'status': self.file_status})
        if method == 'DELETE':
            del self.files[fid]
            return Response(200, {'message': 'ok'})
        return Response(200, self.public_file(f))

    def chat(self, user, body):
        """La réponse liste les fichiers que le modèle a « vus »."""
        modelid = body['model']
        model = self.models.get(modelid)
        if model is None:
            if modelid not in self.base_models:
                return error(400, 'Model not found')
            model = {'meta': {}, 'params': {}}
        else:
            base = model.get('base_model_id')
            if (modelid not in self.loaded or not self.can(user, model)
                    or base not in self.base_models
                    or (user['role'] != 'admin' and not self.base_grants.get(base))):
                return error(400, 'Model not found')
        meta = model.get('meta') or {}
        attached = []
        if (model['params'].get('function_calling') == 'legacy'
                and (meta.get('capabilities') or {}).get('file_context') is not False):
            attached = [k['id'] for k in meta.get('knowledge') or []]
        attached += [f['id'] for f in body.get('files') or []]
        seen = [f['filename'] for kid in attached
            if kid in self.knowledge and self.can(user, self.knowledge[kid])
            for f in self.files_of(kid)]
        answer = ','.join(sorted(seen)) or 'aucun document'
        return Response(200, {'choices': [{'message': {'content': answer}}]})


class FakeSession:
    """Remplace ``requests.Session``."""

    def __init__(self, server):
        self.server = server
        self.headers = {}

    def mount(self, prefix, adapter):
        pass

    def _send(self, method, url, params=None, json=None, files=None, data=None, **kwargs):
        path = '/' + url.split('//', 1)[1].split('/', 1)[1]
        key = self.headers.get('Authorization', '').replace('Bearer ', '')
        return self.server.request(method, path, key, params, json, files, data)

    def get(self, url, **kwargs):
        return self._send('GET', url, **kwargs)

    def post(self, url, **kwargs):
        return self._send('POST', url, **kwargs)

    def delete(self, url, **kwargs):
        return self._send('DELETE', url, **kwargs)
