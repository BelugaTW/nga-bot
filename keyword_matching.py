"""Pure keyword matcher used by the Discord counter and offline tests."""
import re
import unicodedata


def normalize_weights(weights):
    return {unicodedata.normalize('NFKC', word).lower(): value for word, value in weights.items()}


def build_pattern(weights):
    order = sorted(weights, key=len, reverse=True)
    parts = []
    for word in order:
        part = r'[^\w\s]*'.join(re.escape(char) for char in word)
        if word.isascii():
            part = r'(?<![a-z0-9_])' + part + r'(?![a-z0-9_])'
        parts.append('(?P<w' + str(len(parts)) + '>' + part + ')')
    return (re.compile('|'.join(parts)) if parts else None, order)


def count_words(content, weights, compiled=None):
    weights = normalize_weights(weights)
    pattern, order = compiled if compiled is not None else build_pattern(weights)
    if pattern is None:
        return 0
    content = unicodedata.normalize('NFKC', content).lower()
    content = re.sub(r'https?://\S+', ' ', content)
    return sum(weights[order[int(match.lastgroup[1:])]] for match in pattern.finditer(content))
