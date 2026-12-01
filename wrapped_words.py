"""Deterministic word counting for the "Your year in words" card.

Pure and dependency-free (like wrapped.py). Summaries are tokenised, counted by
DOCUMENT frequency (the number of tickets a word appears in, so one ticket that
repeats a word ten times counts once) and filtered:

  * stop words in English, Portuguese and Spanish (this team writes in a mix);
  * URLs, e-mail addresses, Jira keys (ABC-123), any token containing a digit or
    an underscore, tokens shorter than MIN_WORD_LEN or longer than MAX_WORD_LEN;
  * the PII guard: words in fewer than max(MIN_DOCS_FLOOR, 0.1% of tickets)
    tickets are dropped, so a customer or person name seen in a single ticket
    can never surface;
  * boilerplate: words in more than MAX_DOCS_SHARE (40%) of all tickets are
    dropped (templated summaries);
  * the blocklist (wrapped.WORD_BLOCKLIST) plus, added by compute_wrapped, every word
    part of the display names of the people in the data (see name_words), so a
    colleague's own name can never appear in the cloud.

Possessives ("customer's", "customer\u2019s") count as the bare word: tokens split on the
apostrophe, and the stray one-letter "s" is dropped by the length limit.
"""

import math
import re
import unicodedata

MIN_WORD_LEN = 3
MAX_WORD_LEN = 24
MIN_DOCS_FLOOR = 5          # never show a word seen in fewer tickets than this
MIN_DOCS_SHARE = 0.001      # ... or in fewer than 0.1% of the year's tickets
MAX_DOCS_SHARE = 0.40       # boilerplate: in more than 40% of tickets
TOP_WORDS = 30              # words kept on the card
MIN_WORDS_TO_SHOW = 8       # fewer survivors than this: the card is skipped

_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_EMAIL = re.compile(r"\S+@\S+\.\S+")
_JIRA_KEY = re.compile(r"\b[A-Za-z][A-Za-z0-9]*-\d+\b")
_NAME_SPLIT = re.compile(r"[\s.\-'\u2019]+")
_TOKEN = re.compile(r"\w+", re.UNICODE)

_EN = """
about above after again against all also and any are because been before being below between both but
can cannot could did does doing don down during each few for from further had has have having her here hers
him his how into its itself just more most much must not now off once only other our ours out over own same
she should some such than that the their theirs them then there these they this those through too under until
very was were what when where which while who whom why will with would you your yours yourself isn aren wasn
weren doesn didn hasn haven hadn won wouldn shouldn couldn let get got via per etc one two new use used
"""
_PT = """
ainda alguns algumas algum alguma antes apos após aqui aquela aquele aquilo area até com como contra cada
dela dele deles delas depois desde dos das disso disto entre essa esse essas esses esta estas este estes
está estão ela ele elas eles eram era foi foram fui haja houve isso isto lhe mais mas mesmo meu meus minha
minhas muito muita nas nem nos nossa nosso não nao num numa onde ou outra outro outras outros para pela
pelas pelo pelos pois por porque pra pro sobre ate qual quais quando quem que quer sem ser seu seus sua suas são sao tem
tinha também tambem tem temos teu teus tua tuas uma umas uns vai vão você voce vocês voces
"""
_ES = """
algo algunas algunos ante aquel aquella aquellos aquí así asi aunque cada como con contra cual cuando
de del desde donde dos ella ellas ellos entre era eran esa esas ese eso esos esta estas este esto estos
fue fueron fui hay hasta las les los más mas mis muy nada ni nos nosotros nuestro nuestra para pero poco
por porque que quien quienes sea sean según segun ser sera será sin sobre sus tambien también tanto
tiene tienen todo todos tras una uno unas unos usted ustedes vez voy
"""

STOP_WORDS = frozenset((_EN + _PT + _ES).split())


def tokenize(text):
    """The set of distinct countable words in one ticket summary (deterministic)."""
    if not text:
        return set()
    text = _URL.sub(" ", str(text))
    text = _EMAIL.sub(" ", text)
    text = _JIRA_KEY.sub(" ", text)
    words = set()
    for token in _TOKEN.findall(text.casefold()):
        if (MIN_WORD_LEN <= len(token) <= MAX_WORD_LEN
                and not any(ch.isdigit() or ch == "_" for ch in token)
                and token not in STOP_WORDS):
            words.add(token)
    return words


def doc_frequency_bounds(n_tickets):
    """(min_docs, max_docs): a word must be in min_docs..max_docs tickets to be shown."""
    min_docs = max(MIN_DOCS_FLOOR, math.ceil(n_tickets * MIN_DOCS_SHARE))
    max_docs = n_tickets * MAX_DOCS_SHARE
    return min_docs, max_docs


def select_words(doc_freq, n_tickets, blocklist=(), top=TOP_WORDS):
    """[(word, tickets)] best first: filtered by the rules above, ties by word."""
    min_docs, max_docs = doc_frequency_bounds(n_tickets)
    blocked = {str(w).casefold() for w in blocklist}
    kept = [(w, c) for w, c in dict(doc_freq).items()
            if c >= min_docs and c <= max_docs and w not in blocked]
    kept.sort(key=lambda wc: (-wc[1], wc[0]))
    return kept[:top]



def _strip_accents(word):
    return "".join(c for c in unicodedata.normalize("NFKD", word) if not unicodedata.combining(c))


def name_words(display_names):
    """Casefolded word parts of display names, to keep people out of the cloud.

    Names are split on whitespace, dots, hyphens and apostrophes; parts shorter
    than MIN_WORD_LEN are ignored. Each part is also kept without accents, since
    a summary may spell "Jo\u00e3o" as "joao".
    """
    parts = set()
    for name in display_names:
        if not isinstance(name, str):
            continue
        for part in _NAME_SPLIT.split(str(name).casefold()):
            if len(part) >= MIN_WORD_LEN:
                parts.add(part)
                parts.add(_strip_accents(part))
    return parts
