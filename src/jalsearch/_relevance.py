"""문서 메타데이터와 절 안의 검색 근거를 비교합니다."""

from collections import Counter
from hashlib import sha256
import re

from ._markdown import normalize


_WORD = re.compile(r"[a-z]+(?:\+{2,}|#(?!\w))|\w+")
_HANGUL = re.compile(r"[가-힣]+")
_SENTENCE_END = re.compile(r"(?<=[.!?。！？])\s+")
_PARTICLES = (
    "에게서는", "에게서", "에서의", "에서는", "에서도", "로부터", "으로는",
    "에는", "에도", "에서", "으로", "에게", "한테", "까지", "부터", "처럼",
    "에", "의", "로", "이", "가", "을", "를", "은", "는", "과", "와",
)
_AFTER_FINAL = {"이", "을", "은", "과"}
_AFTER_VOWEL = {"가", "를", "는", "와"}
_REGULAR_ENDINGS = (
    "습니다", "습니까", "니다", "니까", "는다", "는지", "으면", "지만", "더라", "네요", "지요",
    "으니", "음", "지", "고", "면", "다",
)
_OPEN_ENDINGS = ("아요", "어요", "아서", "어서")
_VOWELS = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
_UNCONTRACTED = {"ㅐ": "ㅏ", "ㅓ": "ㅡ", "ㅕ": "ㅣ", "ㅘ": "ㅗ", "ㅙ": "ㅚ", "ㅝ": "ㅜ"}
_NEGATIVE_WORDS = {"안", "못", "않아", "없어", "없이", "아니"}
_NEGATIVE_STEMS = {"않", "없", "아니", "아니하", "안되", "못하", "말"}
_NEGATIVE_AUXILIARIES = {"않", "아니하", "못하", "말"}


def _final(syllable):
    if "가" <= syllable <= "힣":
        return (ord(syllable) - ord("가")) % 28
    return None


def _noun_forms(word):
    for particle in _PARTICLES:
        if not word.endswith(particle) or len(word) == len(particle):
            continue
        stem = word[:-len(particle)]
        final = _final(stem[-1])
        if final is not None:
            if (particle in _AFTER_FINAL and not final) or (particle in _AFTER_VOWEL and final):
                continue
            if (particle == "로" and final not in (0, 8)) or (particle == "으로" and final in (0, 8)):
                continue
        return {word, stem}
    return {word}


def _open_forms(stem):
    # 열린 어미가 붙으며 생긴 모음 축약을 되돌릴 수 있는 경우입니다.
    prefix = stem[:-1]
    syllable = stem[-1]
    if syllable == "해":
        return {prefix + "하"}
    if syllable in {"아", "어", "여"} and prefix:
        return {prefix}
    code = ord(syllable) - ord("가")
    base = ord("가") + code // 588 * 588
    vowel = _VOWELS[code // 28 % 21]
    original = _UNCONTRACTED.get(vowel)
    return {stem, prefix + chr(base + _VOWELS.index(original) * 28)} if original else {stem}


def _predicate_forms(word, contextual):
    if len(word) < 2 or not _HANGUL.fullmatch(word):
        return set()
    # 명사에 붙는 하다의 관형형은 받침을 풀어 어간을 얻습니다.
    if contextual and len(word) > 2 and word[-1] in "한할":
        return {word[:-1] + "하"}
    if contextual and word.endswith("야"):
        # 가야, 해야처럼 축약된 형태와 찾아야, 열어야처럼 어미가 드러난 형태를 풉니다.
        return _open_forms(word[:-1])
    for ending in (*_OPEN_ENDINGS, "요", *_REGULAR_ENDINGS):
        if not word.endswith(ending) or len(word) == len(ending):
            continue
        stem = word[:-len(ending)]
        final = _final(stem[-1])
        if ending in {"니다", "니까"}:
            if final == 17:  # 어간의 마지막 음절에 결합한 -ㅂ니다/-ㅂ니까입니다.
                return {stem[:-1] + chr(ord(stem[-1]) - final)}
            continue
        if final == 20:
            return _open_forms(stem[:-1] + chr(ord(stem[-1]) - final))
        if ending == "요" and final == 0:
            return _open_forms(stem)
        if ending == "다" and final == 4:
            return {stem, stem[:-1] + chr(ord(stem[-1]) - final)}
        return {stem}
    # 명사형 어미 -ㅁ은 앞 음절의 받침에 합쳐집니다.
    final = _final(word[-1])
    if final in (10, 16):
        return {word[:-1] + chr(ord(word[-1]) - final + (8 if final == 10 else 0))}
    return set()


def _word_forms(word, contextual):
    nouns = _noun_forms(word)
    predicates = _predicate_forms(word, contextual)
    # 하다가 붙은 서술어와 독립 명사 표기는 문장 안에서 같은 행위를 가리킬 수 있습니다.
    if contextual:
        nouns.update(stem[:-1] for stem in predicates if len(stem) > 2 and stem.endswith("하"))
    return nouns, predicates


def _index_forms(forms):
    # SQLite 토큰 경계와 Python의 단어 경계가 달라도 동일한 후보를 얻습니다.
    for nouns, predicates in forms:
        for prefix, words in (("n", nouns), ("p", predicates)):
            for word in words:
                data = word.encode("utf-8", errors="surrogatepass")
                yield prefix + (data.hex() if len(data) <= 128 else "h" + sha256(data).hexdigest())
        if "못하" in predicates:
            yield "n" + "못".encode("utf-8").hex()


def index_terms(text):
    """일치와 문서 내 보강에 쓰는 형태를 모두 색인합니다."""
    return " ".join(sorted(set(_index_forms(
        _word_forms(word, contextual)
        for word in set(_WORD.findall(normalize(text)))
        for contextual in (False, True)
    ))))


def _shortest_span(matches, total):
    """한 문장에서 일치 단어를 모두 담는 가장 짧은 범위를 반환합니다."""
    counts = Counter()
    start, width = 0, len(matches)
    for end, terms in enumerate(matches):
        counts.update(terms)
        while len(counts) == total:
            width = min(width, end - start + 1)
            for term in matches[start]:
                counts[term] -= 1
                if not counts[term]:
                    del counts[term]
            start += 1
    return width


class Query:
    def __init__(self, text):
        tokens = _WORD.findall(normalize(text))
        self.phrase = f" {' '.join(tokens)} "
        self.terms = tuple(dict.fromkeys(tokens))
        self.forms = tuple(_word_forms(term, contextual=False) for term in self.terms)
        self.context_forms = tuple(_word_forms(term, contextual=True) for term in self.terms)
        self.indices = set(range(len(self.terms)))
        self.negative = {
            i for i, (term, (_, stems)) in enumerate(zip(self.terms, self.forms))
            if term in _NEGATIVE_WORDS or stems & _NEGATIVE_STEMS
        }
        self.required = self.negative | {i for i, (_, stems) in enumerate(self.forms) if stems}
        self.question_tail = set()
        if tokens and re.fullmatch(r"[가-힣]는지", tokens[-1]):
            self.question_tail.add(self.terms.index(tokens[-1]))
        self.neutral = bool(
            not self.negative and tokens and tokens[-1].endswith(("는지", "은지", "나요", "까요", "습니까"))
        )

    def index_terms(self, *, stems=False):
        forms = (*self.forms, *self.context_forms)
        if stems and len(self.terms) == 1:
            forms += ((set(), set(self.terms)),)
        return sorted(set(_index_forms(forms)))

    def matches_word_start(self, heading, body):
        """한 단어 질의의 표기와 기존 활용형이 함께 일치하는지 확인합니다."""
        term, = self.terms
        for word in _WORD.findall(f"{heading} {body}"):
            if word.startswith(term):
                nouns, predicates = _word_forms(word, contextual=True)
                if term in nouns or term in predicates:
                    return True
        return False

    def _matches(self, tokens, contextual=False):
        section_nouns, section_predicates = set(), set()
        for word in set(tokens):
            nouns, predicates = _word_forms(word, contextual)
            section_nouns.update(nouns)
            section_predicates.update(predicates)
        if "못하" in section_predicates:
            section_nouns.add("못")
        forms = self.context_forms if contextual else self.forms
        return {
            i for i, (nouns, predicates) in enumerate(forms)
            if nouns & section_nouns or predicates & section_predicates
        }

    def matching_terms(self, text, contextual=False):
        return self._matches(_WORD.findall(normalize(text)), contextual)

    def _sentence_cues(self, words, matches):
        verbs = [_predicate_forms(word, contextual=True) for word in words]
        negated = set()
        obligations = set()
        for i, (word, next_word, following) in enumerate(zip(words, words[1:], verbs[1:])):
            if matches[i] - self.negative and verbs[i]:
                if word.endswith("지") and following & _NEGATIVE_AUXILIARIES:
                    negated.add(i)
                if word.endswith("야") and following & {"하", "되"} and not next_word.endswith("지"):
                    obligations.add(i)
                if word.endswith("면"):
                    spaced = next_word == "안" and i + 2 < len(verbs) and "되" in verbs[i + 2]
                    if "안되" in following or spaced:
                        negated.add(i)
            if word in {"안", "못"} and following and matches[i + 1] - self.negative:
                negated.add(i + 1)
        explicit_negative = any(
            terms & self.negative and (word in _NEGATIVE_WORDS or stems & _NEGATIVE_STEMS)
            for word, terms, stems in zip(words, matches, verbs)
        )
        return bool(negated) or explicit_negative, bool(obligations - negated)

    def _body_rank(self, tier, details, sentences):
        # 두 단어 이하인 탐색 질의는 기존 일치 순서를 따릅니다.
        if len(self.terms) < 3:
            return (0, tier, 0, 0, 0, *details)
        cached = {}
        evidence = []
        for sentence in sentences:
            words = _WORD.findall(sentence)
            matches = []
            for word in words:
                if word not in cached:
                    cached[word] = self._matches((word,), contextual=True)
                matches.append(cached[word])
            size = len(set().union(*matches) - self.negative)
            if size:
                evidence.append((size, words, matches))
        if not evidence:
            return (0, tier, 0, 0, 0, *details)
        most = max(size for size, _, _ in evidence)
        ranks = []
        for size, words, matches in evidence:
            if size != most:
                continue
            negative, obligation = self._sentence_cues(words, matches)
            # 관련 단어가 두 개 이상인 문장 안에서만 정책 방향을 비교합니다.
            conflict = size >= 2 and not self.neutral and negative != bool(self.negative)
            support = [terms - self.negative for terms in matches]
            span = _shortest_span(support, size)
            # 근거 단어 수와 그 단어들이 차지한 범위를 함께 반영합니다.
            density = size * size / span
            ranks.append((int(conflict), tier, -density, -int(obligation and not self.neutral), -size, *details))
        return min(ranks)

    def section_match(self, heading, body, metadata, *, corroborate):
        heading_tokens = _WORD.findall(heading)
        body_tokens = _WORD.findall(body)
        if self.phrase in f" {' '.join(heading_tokens)} ":
            return self._body_rank(0, (0,), _SENTENCE_END.split(body)), set()
        if self.phrase in f" {' '.join(body_tokens)} ":
            sentences = _SENTENCE_END.split(body)
            if any(self.phrase in f" {' '.join(_WORD.findall(sentence))} " for sentence in sentences):
                return self._body_rank(1, (0,), sentences), set()
        tokens = heading_tokens + body_tokens
        local = self._matches(tokens)
        total = len(self.terms)
        if len(local) == total:
            details = (total - len(set(tokens).intersection(self.terms)),)
            return self._body_rank(2, details, _SENTENCE_END.split(body)), local
        # 문서 정보는 맥락을 보완합니다. 활용형과 부정 표현은 절 안에서 확인합니다.
        if (
            len(local) * 2 > total
            and (local | metadata) == self.indices
            and self.required <= local
            and (self.required or metadata != self.indices)
        ):
            return self._body_rank(3, (total - len(local),), _SENTENCE_END.split(body)), local
        return None, self._matches(tokens, contextual=True) if corroborate and total >= 5 else set()

    def has_anchor(self, terms):
        return len(self.terms) >= 5 and len(terms) * 2 > len(self.terms)

    def corroborated_rank(self, body, local, metadata, document):
        # 다른 절의 단서는 한 단어까지만 보완에 쓰고, 나머지 근거는 이 절과 메타데이터에서 찾습니다.
        if not document - local or len(document - (local | metadata)) > 1:
            return None
        body_terms = self.matching_terms(body, contextual=True)
        missing = self.indices - (document | metadata)
        if not self.has_anchor(body_terms) or (self.required - missing) - body_terms:
            return None
        if self.negative - body_terms or len(missing) > 1:
            return None
        sentences = _SENTENCE_END.split(body)
        if self.negative:
            sentence_terms = (self.matching_terms(sentence, contextual=True) for sentence in sentences)
            if not any(self.has_anchor(terms) and self.required <= terms for terms in sentence_terms):
                return None
        # 짧은 간접 의문형이나, 일곱 단어 이상 중 본문에서 두 단어 이하만 빠진 질의는
        # 표현 차이로 남은 한 단어를 허용합니다. 부정 표현은 본문에서 확인합니다.
        if missing - self.question_tail and not (
            len(self.terms) >= 7 and len(body_terms) >= len(self.terms) - 2 and not missing & self.required
        ):
            return None
        return self._body_rank(4, (len(missing), -len(body_terms), -len(local)), sentences)
