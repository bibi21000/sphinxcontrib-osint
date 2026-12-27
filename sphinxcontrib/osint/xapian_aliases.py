# -*- encoding: utf-8 -*-
"""Extension d'une requête aux noms alternatifs (``altlabels``).

À l'indexation, les groupes de noms (libellé + ``altlabels``) des pays,
villes, organisations et personnes sont stockés dans les métadonnées de la
base. À la recherche, un nom connu trouvé dans la requête est remplacé par un
« OU » entre tous les noms de son groupe, chacun cherché comme une expression.
"""
from __future__ import annotations

import json

import xapian
from unidecode import unidecode

METADATA_KEY = 'aliases'
# Au-delà, la requête contient une syntaxe booléenne : on ne la touche pas
_OPERATORS = {'AND', 'OR', 'NOT', 'XOR', 'NEAR', 'ADJ'}


def terms(text, fold=True):
    """Les mots de ``text`` tels que Xapian les indexe (sans racinisation).

    ``fold`` : sans les accents, comme dans l'index.
    """
    doc = xapian.Document()
    generator = xapian.TermGenerator()
    generator.set_document(doc)
    generator.index_text(unidecode(text or '') if fold else text or '')
    found = []
    for item in doc.termlist():
        word = item.term.decode('utf-8')
        found.extend((position, word) for position in item.positer)
    return tuple(word for _, word in sorted(found))


def build_groups(quest):
    """Les groupes de noms de la quête (ceux d'au moins deux noms)."""
    groups = []
    for entries in (quest.countries, quest.cities, quest.orgs, quest.idents):
        for obj in entries.values():
            altlabels = getattr(obj, 'altlabels', None)
            if not altlabels:
                continue
            labels = {}
            for label in [obj.slabel] + altlabels.replace('\\n', ' ').split('|'):
                label = ' '.join((label or '').split())
                if terms(label):
                    labels.setdefault(terms(label), label)
            if len(labels) > 1:
                groups.append(list(labels.values()))
    return groups


def load_table(raw):
    """``{mots d'un nom: [tous les noms associés]}`` depuis les métadonnées."""
    table = {}
    for group in json.loads(raw) if raw else []:
        for label in group:
            # un nom partagé par deux entités réunit leurs groupes
            known = table.setdefault(terms(label), [])
            known.extend(name for name in group if name not in known)
    return table


def split_query(query, table):
    """Sépare les noms connus du reste de la requête.

    Retourne ``(reste, [(texte trouvé, noms)])``. Le plus long nom l'emporte.
    Une requête avec guillemets ou opérateurs est explicite : inchangée.
    """
    chunks = query.split()
    if (not table or '"' in query
            or any(c in _OPERATORS or c[0] in '+-~' or ':' in c for c in chunks)):
        return query, []
    words = [terms(chunk) for chunk in chunks]
    longest = max(len(key) for key in table)
    rest, matches, start = [], [], 0
    while start < len(chunks):
        found, key = None, ()
        for end in range(start, len(chunks)):
            key += words[end]
            if len(key) > longest:
                break
            if key in table and words[start] and words[end]:
                found = (end + 1, table[key])
        if found:
            matches.append((' '.join(chunks[start:found[0]]), found[1]))
            start = found[0]
        else:
            rest.append(chunks[start])
            start += 1
    return ' '.join(rest), matches


def names_query(labels):
    """« OU » entre les noms, chacun cherché comme une expression."""
    queries = []
    for label in labels:
        words = [xapian.Query(word) for word in terms(label)]
        queries.append(words[0] if len(words) == 1 else
            xapian.Query(xapian.Query.OP_PHRASE, words, len(words)))
    return xapian.Query(xapian.Query.OP_OR, queries)


def highlight_query(query, matches):
    """Les mots à surligner dans les extraits.

    Les extraits sont tirés du texte d'origine, accentué : on cherche chaque
    mot avec et sans accents, sans exiger l'expression entière.
    """
    texts = [query] + [label for _, labels in matches for label in labels]
    words = dict.fromkeys(word for text in texts for fold in (True, False)
                          for word in terms(text, fold))
    return xapian.Query(xapian.Query.OP_OR, [xapian.Query(word) for word in words])


def variants(query, matches, limit=20):
    """La requête réécrite avec chacun des autres noms (rerank flou)."""
    found = [query]
    for text, labels in matches:
        found.extend(query.replace(text, label, 1) for label in labels)
    return list(dict.fromkeys(found))[:limit]
