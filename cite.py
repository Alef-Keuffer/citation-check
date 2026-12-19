#!/usr/bin/env python3
"""Checks the report's citations against the cited sources. Changes nothing.

Usage, from anywhere in the repo:
  cite.py list [FILE...]            each citation in the report (or in FILEs), resolved to its source's pages; exits 1 on a FAIL
  cite.py text KEY [LOCATOR]        prints the cited chapter or section of KEY's source, or all of it
  cite.py quote KEY LOCATOR QUOTE   exits 0 if QUOTE is verbatim in that text; otherwise says where in the source it is
  cite.py --self-test
"""
import functools, html, os, re, subprocess, sys, tempfile, unicodedata
from collections import Counter, namedtuple
from pathlib import Path

# outline: (depth, title, first page) per entry, in order. A web page or EPUB has a page per line.
Source = namedtuple('Source', 'name unit outline pages')
NUMBER = re.compile(r'(?:chapter\s+)?(\d+(?:\.\d+)*)\.?(?=[\s:]|$)', re.I)
LOCATOR = re.compile(r'(?:chs?|secs?)\.\s*(\d+(?:\.\d+)*)(?:\s*[–-]\s*(\d+(?:\.\d+)*))?')
PAGES = re.compile(r'(?:\s*,\s*)?pp?\.\s*(\d+)(?:\s*[–-]\s*(\d+))?')  # printed pages, after a section or alone
SLIDES = re.compile(r'slides?\s+(\d+)(?:\s*[–-]\s*(\d+))?')  # a lecture deck: slide N is PDF page N
CITATION = re.compile(r'\[([^\[\]]*@[^\[\]]*)\]')
PAGE = re.compile(r'\((?:PDF )?pp?\.\s*[\divxlc][^)]*\)', re.I)  # a passage's location: (p. 71), (PDF p. 104)


class Fail(Exception):
    pass


def run(*cmd, data=None):
    try:
        return subprocess.run(cmd, input=data, capture_output=True, text=True, errors='replace', check=True).stdout
    except subprocess.CalledProcessError as e:
        raise Fail(f'{cmd[0]} failed: {e.stderr.strip()}')


def git_path(arg):
    return Path(run('git', 'rev-parse', '--path-format=absolute', arg).strip())


@functools.cache
def bib():
    """Each entry of report/references.bib as {field: value}, by key."""
    text = Path('report/references.bib').read_text()
    return {m[1]: dict(re.findall(r'^\s*(\w+)\s*=\s*\{(.*)\},?$', m[2], re.M))
            for m in re.finditer(r'^@\w+\{([^,\s]+),(.*?)^\}', text, re.M | re.S)}


@functools.cache
def front_digits(book):
    """The digits on a PDF's first 20 pages or an EPUB's first 200 lines, where a book prints its ISBN."""
    if book.suffix == '.epub':
        # shortcut: an EPUB that prints its ISBN past line 200 won't match; read further if one turns up.
        return re.sub(r'\D', '', '\n'.join(epub_lines(book)[:200]))
    return re.sub(r'\D', '', run('pdftotext', '-l', '20', str(book), '-'))


@functools.cache
def epub_lines(epub):
    """The EPUB's text as Markdown lines, read in place."""
    return markdown_lines(run('pandoc', '-f', 'epub', '-t', 'markdown_strict-raw_html', '--wrap=none', str(epub)))


def markdown_lines(md):
    """MD's lines with images dropped and links reduced to their text."""
    md = re.sub(r'!\[[^\]]*\]\([^)]*\)[ \t]*', '', md)
    return [re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', line) for line in md.splitlines()]


def lines_source(name, lines):
    """A source with a page per line, outlined by its Markdown headings."""
    outline = [(len(m[1]), m[2], i) for i, line in enumerate(lines, 1) if (m := re.match(r'(#+) +(\S.*)', line))]
    return Source(name, 'lines', outline, lines)


def book_file(books, entry):
    """The PDF or EPUB in BOOKS that the entry's file field names, or that prints its isbn or eisbn."""
    if 'file' in entry:
        path = books / entry['file']
        if not path.is_file():
            raise Fail(f'no {path}')
        return path
    isbns = [entry[f] for f in ('isbn', 'eisbn') if f in entry]
    path = next((p for p in sorted(books.glob('*.pdf')) + sorted(books.glob('*.epub'))
                 if any(re.sub(r'\D', '', i) in front_digits(p) for i in isbns)), None)
    if path is None:
        raise Fail(f'no PDF or EPUB in {books} prints ISBN {" or ".join(isbns)}')
    return path


@functools.cache
def source(key):
    """KEY's source: the PDF or EPUB in docs/books that prints the entry's isbn or eisbn or is named by its file field, or the page at its url."""
    entry = bib().get(key)
    if entry is None:
        raise Fail(f'{key} is not in report/references.bib')
    if {'isbn', 'eisbn', 'file'} & entry.keys():
        # docs/books is untracked, so a worktree has none: read the main checkout's.
        path = book_file(git_path('--git-common-dir').parent / 'docs/books', entry)
        if path.suffix == '.epub':
            return lines_source(path.name, epub_lines(path))
        xml = run('pdftohtml', '-xml', '-i', '-q', '-stdout', '-f', '1', '-l', '1', str(path))
        outline, depth = [], 0
        for m in re.finditer(r'<(/?)outline>|<item page="(\d+)">(.*?)</item>', xml):
            if m[2]:
                outline.append((depth, html.unescape(m[3]), int(m[2])))
            else:
                depth += -1 if m[1] else 1
        return Source(path.name, 'PDF pp.', outline, run('pdftotext', str(path), '-').split('\f')[:-1])
    if 'url' in entry:
        md = run('pandoc', '-f', 'html', '-t', 'markdown_strict-raw_html', '--wrap=none', data=run('curl', '-fsSL', entry['url']))
        return lines_source(entry['url'], markdown_lines(md))
    raise Fail(f'{key} has no isbn, eisbn, file or url in report/references.bib')


def number(title):
    m = NUMBER.match(title)
    return m and m[1]


def span(outline, n, end, exact):
    """First and last page of the outline entry numbered N, subsections included; END is the source's last page.
    EXACT when each entry starts its own page, as each line of HTML does."""
    found = [i for i, (_, title, _) in enumerate(outline) if number(title) == n]
    if not found:
        raise Fail(f'the source has no chapter or section {n}')
    i = min(found, key=lambda i: outline[i][0])  # a chapter, not a numbered list inside one
    depth, _, first = outline[i]
    for d, title, page in outline[i + 1:]:
        m = number(title)
        if d < depth or d == depth and m and not (m + '.').startswith(n + '.'):
            # A chapter starts on a new page; a section may start on the page where the one before it ends.
            # shortcut: so a section's range ends on the next one's first page, and a passage from there passes; cut at its heading if that misleads.
            return first, page - 1 if exact or '.' not in (m or '') else page
    return first, end


def section(src, n, exact):
    """First and last page of section N of SRC. A PDF outline may stop above it, as 29148's stops at 5.2.8:
    then it is found under its parent by its number on a line of its own, and ends where the next heading not under it starts."""
    try:
        return span(src.outline, n, len(src.pages), exact)
    except Fail:
        if exact or '.' not in n:
            raise
    first, last = section(src, n.rsplit('.', 1)[0], exact)
    start = None
    for page in range(first, last + 1):
        for line in src.pages[page - 1].splitlines():
            m = line.strip(' \ufeff')
            if not re.fullmatch(r'\d+(?:\.\d+)+', m):
                continue
            if start is None and m == n:
                start = page
            elif start is not None and not (m + '.').startswith(n + '.'):
                return start, page
    if start is None:
        raise Fail(f'the source has no chapter or section {n}')
    return start, last


def pages(src, locator):
    """The first and last page of SRC that LOCATOR cites: all of it when there is no locator."""
    end = len(src.pages)
    if not locator:
        return 1, end
    if m := SLIDES.fullmatch(locator.strip()):
        first, last = int(m[1]), int(m[2] or m[1])
        if not 1 <= first <= last <= end:
            raise Fail(f'the source has slides 1-{end}')
        return first, last
    loc = locator.strip()
    sec = LOCATOR.match(loc)
    rest = loc[sec.end():] if sec else loc
    page = PAGES.fullmatch(rest) if rest else None
    if rest and not page:
        raise Fail(f'cite.py reads only ch., chs., sec., secs., p., pp., slide and slides; find "{locator}" in `cite.py text`')
    first, last = 1, end
    if sec:
        exact = src.unit == 'lines'
        first, last = section(src, sec[1], exact)[0], section(src, sec[2] or sec[1], exact)[1]
    if page:
        if src.unit == 'lines':
            raise Fail(f'{src.name} has no printed pages')
        pfirst, plast = printed(src, page[1]), printed(src, page[2] or page[1])
        if not first <= pfirst <= plast <= last:
            raise Fail(f'{page[0].lstrip(", ")} is not in {sec[0]}, which is {src.unit} {first}-{last}')
        first, last = pfirst, plast
    return first, last


def printed(src, n):
    """The PDF page that prints page number N in its running header or footer."""
    # shortcut: reads arabic numbers only; front matter's roman pages need a roman parser if cited.
    numbers = {i: int(p) for i, text in enumerate(src.pages, 1) if (p := page_number(text))}
    hits = [i for i, p in numbers.items() if p == int(n)]
    if not hits:
        raise Fail(f'the source prints no page {n}')
    # A contents page also shows numbers; the true page sits at the offset most pages share.
    offsets = Counter(i - p for i, p in numbers.items())
    return max(hits, key=lambda i: offsets[i - int(n)])


def page_number(text):
    """The page number TEXT prints: the standalone number nearest its top or bottom edge, footer first, or None."""
    lines = [line for line in (line.strip(' \ufeff') for line in text.splitlines()) if line]
    # Extraction can drop the footer's number a few lines into the page, so look 4 lines deep.
    for line in [edge[d] for d in range(min(4, len(lines))) for edge in (lines[::-1], lines)]:
        if line.isdecimal():
            return line
    return None


def locate(key, locator=''):
    """KEY's source, and the first and last page LOCATOR cites."""
    src = source(key)
    return src, *pages(src, locator)


def norm(text):
    """TEXT without case, punctuation or spacing, so a passage matches across line breaks and hyphenation."""
    return re.sub(r'[\W_]', '', unicodedata.normalize('NFKC', text).casefold())


def where(src, passage):
    """The page that holds PASSAGE, with the outline entries it sits under, or None."""
    page = next((p for p, text in enumerate(src.pages, 1) if norm(passage) in norm(text)), None)
    if page is None:
        return None
    path = {}
    for d, title, first in src.outline:
        if first > page:
            break
        path = {k: v for k, v in path.items() if k < d} | {d: title}
    return f'{src.unit} {page}: ' + ' > '.join(path.values())


def footnote(text):
    """The footnote that TEXT starts with, ^[...], without its brackets; '' when there is none."""
    if not text.startswith('^['):
        return ''
    depth = 0
    for i, ch in enumerate(text[1:], 1):
        depth += {'[': 1, ']': -1}.get(ch, 0)
        if depth == 0:
            return text[2:i]
    return text[2:]


def citations(line):
    """(key, locator, claim, note) for each citation on LINE; the claim is its sentence up to the citation, the note the footnote after it."""
    for m in CITATION.finditer(line):
        claim = re.split(r'(?<=[.!?])\s+', line[:m.start()])[-1].strip()
        note = footnote(line[m.end():])
        for part in m[1].split(';'):
            if c := re.search(r'(?<!\w)-?@([^\s,;]+?)(?:\s*,\s*(.*?))?\s*$', part):
                yield c[1], c[2] or '', claim, note


def report_files():
    """The report's files, in the order report/pandoc.yaml builds them."""
    return [Path('report', f) for f in re.findall(r'\$\{\.\}/(\S+\.md)', Path('report/pandoc.yaml').read_text())]


def main(cmd='', *args):
    if cmd == '--self-test':
        return self_test()
    os.chdir(git_path('--show-toplevel'))
    if cmd == 'list':
        status = 0
        for path in [Path(a) for a in args] or report_files():
            for no, line in enumerate(path.read_text().splitlines(), 1):
                for key, locator, claim, note in citations(line):
                    cited = f'{path}:{no}: [@{key}' + (f', {locator}]' if locator else ']')
                    try:
                        src, first, last = locate(key, locator)
                        if src.unit == 'lines' and (page := PAGE.search(note)):
                            raise Fail(f'{src.name} has no pages to check {page[0]} against; a passage from it carries no location')
                        print(f'{cited} -> {src.name}, {src.unit} {first}-{last}\n    {claim}')
                    except Fail as e:
                        print(f'FAIL {cited}: {e}')
                        status = 1
        return status
    if cmd == 'text' and 1 <= len(args) <= 2:
        src, first, last = locate(*args)
        print('\n'.join(src.pages[first - 1:last]))
        return 0
    if cmd == 'quote' and len(args) == 3:
        key, locator, passage = args
        src, first, last = locate(key, locator)
        cited = f'{src.name}, {src.unit} {first}-{last}'
        if len(norm(passage)) < 30:
            raise Fail('quote at least a sentence')
        if norm(passage) in norm('\n'.join(src.pages[first - 1:last])):
            print(f'OK: in {cited}')
            return 0
        found = where(src, passage)
        print(f'FAIL: not in {cited}; ' + (f'it is on {found}' if found else 'nor on any one page of the source'))
        return 1
    print(__doc__)
    return 2


def self_test():
    assert list(citations('First. Then a claim [@a, ch. 2; see @b-c].')) == [('a', 'ch. 2', 'Then a claim', ''), ('b-c', '', 'Then a claim', '')]
    noted = list(citations('A claim [@r]^["Steps [sic]: first." (p. 117)]. Next [@s]^["x"].'))
    assert [n for *_, n in noted] == ['"Steps [sic]: first." (p. 117)', '"x"']
    note = noted[0][3]
    assert note == '"Steps [sic]: first." (p. 117)' and PAGE.search(note) and PAGE.search('"x" (PDF p. 4)') and not PAGE.search('"see p. 4 of it"')
    assert not list(citations('Mail [me@x.org] about Table \\ref{tab:x}.'))
    flat = [(1, '2 Decomposition', 10), (1, '2.1 What', 10), (1, '2.1.1 Why', 11), (1, '2.2 Defining', 14),
            (1, 'Summary', 20), (1, '3 IPC', 22)]
    assert span(flat, '2', 99, False) == (10, 21)
    assert span(flat, '2.1', 99, False) == (10, 14)
    assert span(flat, '3', 99, False) == (22, 99)
    nested = [(1, 'PART I', 1), (2, 'CHAPTER 1: Essential', 2), (3, 'Defined', 3), (2, 'CHAPTER 2: Customer', 9),
              (3, 'A template', 10), (4, '1. Introduction', 10), (1, 'PART II', 20)]
    assert span(nested, '1', 99, False) == (2, 8)
    assert span(nested, '2', 99, False) == (9, 19)
    page = [(2, '13.2. Isolation \\#', 44), (3, 'Important', 60), (3, '13.2.1. Read Committed', 128),
            (3, '13.2.2. Repeatable Read', 166), (2, 'Submit correction', 273)]
    assert span(page, '13.2.1', 300, True) == (128, 165)
    assert span(page, '13.2.2', 300, True) == (166, 272)
    try:
        span(flat, '4', 99, False)
        raise AssertionError('a missing section resolved')
    except Fail:
        pass
    assert LOCATOR.fullmatch('secs. 2.2.2–2.2.4').groups() == ('2.2.2', '2.2.4')
    deck = Source('slides', 'PDF pp.', [], ['title', 'two', 'three', 'four'])
    assert pages(deck, 'slide 2') == (2, 2)
    assert pages(deck, 'slides 2–3') == (2, 3)
    try:
        pages(deck, 'slide 5')
        raise AssertionError('a missing slide resolved')
    except Fail:
        pass
    # A standard whose outline stops at three levels and that prints its page numbers in the footer.
    std = Source('std', 'PDF pp.', [(1, '5 Concepts', 1), (2, '5.2 Requirements', 1), (3, '5.2.8 Attributes', 2),
                                    (3, '5.2.9 Next', 4), (1, '6 Processes', 5), (3, '6.4.3 Activities', 5)],
                 ['ISO\n5.2.7\nLanguage\n9', 'ISO\n5.2.8\nAttributes\n5.2.8.1\nGeneral, see 5.2.8.2\n10',
                  'ISO\nUnique.\n5.2.8.2\nIdentification\n11', 'ISO\n5.2.8.3\nPriority\n5.2.9\nNext\n12',
                  'ISO\n6.4.3\nActivities\n6.4.3.5\nVerify\n13', 'ISO\nmore\n14'])
    assert pages(std, 'sec. 5.2.8') == (2, 4)
    assert pages(std, 'sec. 5.2.8.1') == (2, 3)
    assert pages(std, 'sec. 5.2.8.2') == (3, 4)
    assert pages(std, 'sec. 5.2.8.3') == (4, 4)
    assert pages(std, 'sec. 6.4.3.5') == (5, 6)
    assert pages(std, 'p. 11') == (3, 3)
    assert pages(std, 'pp. 11–12') == (3, 4)
    assert pages(std, 'sec. 5.2.8.2, p. 11') == (3, 3)
    assert pages(std, 'sec. 6.4.3.5, pp. 13-14') == (5, 6)
    for missing in ('p. 15', 'sec. 5.2.8.4', 'sec. 5.2.8.2, p. 9', 'sec. 5.2.8.2 p. 11 and on'):
        try:
            pages(std, missing)
            raise AssertionError(f'{missing} resolved')
        except Fail:
            pass
    # Text extraction can drop the footer's page number into the page's last lines, above a list item.
    deep = Source('deep', 'PDF pp.', [], ['Body, see clause 4\n3\nmore\n7', 'Body\nlist:\na)\n8\nname;\n﻿\n© Org\n© Org'])
    assert pages(deep, 'p. 8') == (2, 2)
    # A table of contents lists page numbers on lines of their own; the page that prints the number is the one in sequence.
    toc = Source('toc', 'PDF pp.', [], ['Contents\nScope 1\nTerms\n3', 'Foreword', 'Body\n1', 'Body\n2', 'Body\n3'])
    assert pages(toc, 'p. 3') == (5, 5)
    assert norm('Plan to re-\nsolve all “TBDs” ﬁrst') == norm('plan to resolve all TBDs first')
    src = Source('book', 'PDF pp.', nested, ['', 'Essential text', 'Defined: plan to resolve all TBDs first'])
    assert where(src, 'plan to resolve all TBDs first') == 'PDF pp. 3: PART I > CHAPTER 1: Essential > Defined'
    book = lines_source('book', markdown_lines('# ![](i.jpg) Introduction\nWhy\n# 1 ![](i.jpg) START\nSee [the docs](http://x).\n'
                                               '## ROOTS\ntext\n# 2 ![](i.jpg) DEFINE\nmore'))
    assert book.outline[:2] == [(1, 'Introduction', 1), (1, '1 START', 3)] and book.pages[3] == 'See the docs.'
    assert pages(book, 'ch. 1') == (3, 6)
    try:
        pages(book, 'ch. 1, p. 4')
        raise AssertionError('a page resolved in a source with no printed pages')
    except Fail:
        pass
    with tempfile.TemporaryDirectory() as tmp:
        epub = Path(tmp, 'book.epub')
        run('pandoc', '-o', str(epub), '--metadata', 'title=Book', data='eISBN: 978-0-307-88791-7\n\n# 1 Start\n\nInnovation accounting works in three steps.\n')
        assert 'Innovation accounting works in three steps.' in epub_lines(epub)
        assert '9780307887917' in front_digits(epub)
        assert book_file(Path(tmp), {'isbn': '978-0-307-88789-4', 'eisbn': '978-0-307-88791-7'}) == epub
        try:
            book_file(Path(tmp), {'isbn': '978-0-307-88789-4'})
            raise AssertionError('a book that prints another ISBN matched')
        except Fail:
            pass
    print('self-test ok')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main(*sys.argv[1:]))
    except Fail as e:
        sys.exit(f'FAIL: {e}')
