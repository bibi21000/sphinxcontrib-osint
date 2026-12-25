"""
Doublures des bibliothèques du plugin analyse (nltk, spaCy, TextBlob,
langdetect, iso639, wordcloud, matplotlib) : ni réseau, ni modèle, ni corpus
à télécharger, et aucune de ces dépendances n'a besoin d'être installée.
"""
from __future__ import annotations

from types import SimpleNamespace

from sphinxcontrib.osint.plugins import analyselib

ENGINE_CLASSES = [analyselib.Engine, analyselib.NltkEngine, analyselib.SpacyEngine,
    *analyselib.ENGINES.values()]


class Chunk:
    def __init__(self, label, names):
        self._label, self._names = label, names

    def label(self):
        return self._label

    def leaves(self):
        return [(name, 'NNP') for name in self._names]


def fake_nlp(*entities):
    """Un modèle spaCy qui trouve toujours les mêmes entités (texte, label)."""
    def nlp(text):
        return SimpleNamespace(ents=[SimpleNamespace(text=t, label_=lab) for t, lab in entities])
    return nlp


def fake_nltk(chunks=(), pos_tag=None):
    downloads = []
    return SimpleNamespace(
        downloads=downloads,
        download=lambda resource, **kwargs: downloads.append(resource),
        data=SimpleNamespace(path=[]),
        tag=SimpleNamespace(pos_tag=pos_tag or (lambda tokens, **kwargs: [(t, 'NN') for t in tokens])),
        chunk=SimpleNamespace(ne_chunk=lambda tags: list(chunks)),
    )


class FakeWordCloud:
    def __init__(self, **kwargs):
        pass

    def generate_from_frequencies(self, frequencies):
        return self


def fake_pyplot():
    def savefig(path, **kwargs):
        with open(path, 'wb') as handle:
            handle.write(b'\x89PNG\r\n\x1a\n')

    return SimpleNamespace(imshow=lambda *args, **kwargs: None,
        axis=lambda *args: None, savefig=savefig)


def modules(lang='en', stopwords=('the', 'and'), polarity=0.5, compound=0.8):
    """Les attributs _imp_* à poser sur les classes d'engines."""
    vader = SimpleNamespace(polarity_scores=lambda text: {
        'pos': 0.6666, 'neu': 0.3, 'neg': 0.0334, 'compound': compound})
    return {
        '_imp_wordcloud': SimpleNamespace(WordCloud=FakeWordCloud),
        '_imp_matplotlib_pyplot': fake_pyplot(),
        '_imp_langdetect': SimpleNamespace(detect=lambda text: lang),
        '_imp_iso639': SimpleNamespace(Language=SimpleNamespace(
            from_part1=lambda code: SimpleNamespace(name='English'))),
        '_imp_nltk': fake_nltk(),
        '_imp_nltk_tokenize': SimpleNamespace(word_tokenize=lambda text, **kwargs: text.split()),
        '_imp_nltk_corpus': SimpleNamespace(stopwords=SimpleNamespace(
            words=lambda name: list(stopwords))),
        '_imp_nltk_sentiment': SimpleNamespace(SentimentIntensityAnalyzer=lambda: vader),
        '_imp_textblob': SimpleNamespace(TextBlob=lambda text: SimpleNamespace(
            sentiment=SimpleNamespace(polarity=polarity, subjectivity=0.4444))),
    }


def install(**kwargs):
    for name, value in modules(**kwargs).items():
        for cls in ENGINE_CLASSES:
            setattr(cls, name, value)


def isolate(*others):
    """Générateur pour fixture : restaure les classes d'engines après le test.

    reify_classmethod remplace le descripteur sur la classe : sans ça, une
    doublure (ou un vrai module) resterait en place pour les tests suivants.
    """
    saved = [(cls, dict(cls.__dict__)) for cls in (*ENGINE_CLASSES, *others)]
    try:
        yield
    finally:
        for cls, before in saved:
            for name in list(cls.__dict__):
                if name.startswith('_imp_') or name in ('nlp', '_setup_nltk'):
                    if name in before:
                        setattr(cls, name, before[name])
                    else:
                        delattr(cls, name)
