"""Pure evidence scoring: no filesystem, database, or network access."""
import re
from urllib.parse import urlsplit

TARGETS = ('convorecs', 'arbiter')
METRICS = ('citation', 'mention', 'official_link')


def hostname(url):
    return (urlsplit(url).hostname or '').casefold().removesuffix('.')


def prose(text, official_hosts):
    # Preserve link labels, remove inline destinations and reference definitions.
    # Walk balanced destinations, including escaped parentheses, without limiting
    # Markdown nesting depth or treating a reference ID as displayed prose.
    chunks = []
    start = 0
    cursor = 0
    while cursor < len(text):
        if text[cursor:cursor + 2] == '](':
            depth, end = 1, cursor + 2
            while end < len(text) and depth:
                if text[end] == '\\':
                    end += 2
                    continue
                if text[end] == '(':
                    depth += 1
                elif text[end] == ')':
                    depth -= 1
                end += 1
            if depth == 0:
                chunks.append(text[start:cursor + 1])
                start = cursor = end
                continue
        cursor += 1
    chunks.append(text[start:])
    text = ''.join(chunks)
    text = re.sub(r'(\[[^\]]*\])\[[^\]]*\]', r'\1', text)
    text = re.sub(r'^\s*\[[^\]]+\]:\s*\S+.*$', '', text, flags=re.M)
    text = re.sub(r'https?://[^\s<>]+', '', text, flags=re.I)
    hosts = sorted({h for values in official_hosts.values() for h in values}, key=len, reverse=True)
    for host in hosts:
        text = re.sub(r'(?<![\w.-])' + re.escape(host) + r'\.?(?![\w.-])', '', text, flags=re.I)
    return text


def score_run(run, links, overrides, config):
    """Return six decisions with automatic/final/reason/override_reason fields."""
    result = {}
    body = prose(run['answer_text'], config['official_hosts'])
    for target in TARGETS:
        allowed = {h.casefold().removesuffix('.') for h in config['official_hosts'][target]}
        kinds = {link['kind'] for link in links if hostname(link['url']) in allowed}
        for metric in METRICS:
            if run['status'] != 'completed':
                value, reason = 'unknown', f"Run is {run['status']}; no scored answer."
            elif metric == 'mention':
                pattern = r'(?<!\w)Convo\s?Recs(?!\w)' if target == 'convorecs' else r'(?<!\w)Arbiter(?!\w)'
                match = re.search(pattern, body, flags=re.I)
                if match and target == 'arbiter':
                    value, reason = 'unknown', 'AMBIGUOUS_ARBITER: product identification requires evidence-based review.'
                elif match:
                    value, reason = 'yes', 'Whole-name match in verified answer prose.'
                elif run['text_coverage'] == 'complete':
                    value, reason = 'no', 'Complete answer prose has no whole-name match.'
                else:
                    value, reason = 'unknown', 'Text coverage does not establish absence.'
            elif metric == 'official_link':
                if kinds:
                    value, reason = 'yes', 'Verified link has an exact official hostname.'
                elif run['link_coverage'] == 'complete':
                    value, reason = 'no', 'Complete link inspection has no official link.'
                else:
                    value, reason = 'unknown', 'Link coverage does not establish absence.'
            else:
                if 'source' in kinds:
                    value, reason = 'yes', 'Verified source has an exact official hostname.'
                elif 'unclassified' in kinds:
                    value, reason = 'unknown', 'UNCLASSIFIED_LINK: official link placement is unclear.'
                elif run['link_coverage'] != 'complete':
                    value, reason = 'unknown', 'Link coverage does not establish citation absence.'
                else:
                    value, reason = 'no', 'Complete link inspection has no official source citation.'
            override = overrides.get((target, metric))
            result[target, metric] = {
                'automatic': value, 'final': override['value'] if override else value,
                'reason': reason, 'override_reason': override['reason'] if override else ''}
    return result
