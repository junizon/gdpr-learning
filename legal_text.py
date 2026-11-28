"""Read cited EU provisions from the Publications Office, not an AI model.

Only fixed public legal documents are requested. Never send quiz answers or
personal progress to the source. Extraction is conservative: if a provision
cannot be identified reliably, keep the official link instead.
"""
import re
from urllib.request import Request, urlopen
from bs4 import BeautifulSoup

DOCUMENTS = {
    "gdpr": ("02016R0679-20160504", "GDPR — consolidated text, 4 May 2016"),
    "ehds": ("32025R0327", "European Health Data Space — Official Journal, 5 March 2025"),
    "ai": ("02024R1689-20260727", "AI Act — consolidated text, 27 July 2026"),
    "omnibus": ("32026R1744", "Digital Omnibus on AI — amending regulation"),
}
CELLAR = "https://publications.europa.eu/resource/celex/"
EURLEX = "https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:"

def normalize(value):
    return " ".join(value.split())

def citation_targets(source, location):
    """Return (document, kind, number, paragraph tuple) in citation order."""
    # For amendment questions, show the current operative provision rather
    # than all of the amending act's very long Article 1.
    if source == "omnibus":
        if re.search(r"\b113\b", location):
            return [("ai", "article", "113", ())]
        if re.search(r"\bArt(?:icle)?\.?\s*4\b", location, re.I) or location.strip() == "Art. 1(5)":
            return [("ai", "article", "4", ())]
    if source not in DOCUMENTS:
        return []
    parts = re.split(r"\b(Art(?:icle)?s?\.?|Recitals?|Annex(?:es)?)\s*", location, flags=re.I)
    targets = {}
    for i in range(1, len(parts)-1, 2):
        label, chunk = parts[i].lower(), parts[i+1]
        if label.startswith("annex"):
            for m in re.finditer(r"\b[IVXLCDM]+\b", chunk):
                targets.setdefault((source,"annex",m.group()),set())
            continue
        kind = "recital" if label.startswith("recital") else "article"
        # Parenthetic point numbers are never mistaken for article numbers.
        token = re.compile(r"(?<![\w(])(\d+)(?![\w)])((?:\s*\([^)]*\))*)(?:\s*[–—-]\s*(\d+)(?![\w)])|)(?:\s*[–—-]\s*(\([^)]*\)))?")
        current = None
        for match in token.finditer(chunk):
            n, subs, end, extra = match.groups()
            last = int(end) if end else int(n)
            if last < int(n) or last-int(n)>100:
                continue
            for number in range(int(n),last+1):
                key = (source,kind,str(number))
                current = key
                par = re.match(r"\s*\((\d+)\)",subs or "")
                endpar = re.fullmatch(r"\((\d+)\)",extra or "")
                if kind=="article" and not end and par:
                    first = int(par.group(1))
                    final = int(endpar.group(1)) if endpar and subs.count("(")==1 else first
                    targets.setdefault(key,set()).update(range(first,max(first,final)+1))
                    # Shorthand: Art. 28(3), (10) refers to two paragraphs.
                    tail = chunk[match.end():]
                    for inherited in re.finditer(r"^\s*,\s*\((\d+)\)",tail):
                        targets[key].add(int(inherited.group(1)))
                else:
                    targets.setdefault(key,set())
    return [(doc,kind,n,tuple(sorted(p))) for (doc,kind,n),p in targets.items()]

def fetch_document(source):
    celex, _ = DOCUMENTS[source]
    errors = []
    for url, headers in (
        (CELLAR+celex, {"Accept":"application/xhtml+xml","Accept-Language":"eng"}),
        (EURLEX+celex, {"Accept":"text/html","Accept-Language":"en"}),
    ):
        try:
            request = Request(url, headers={**headers, "User-Agent":"GDPRStudy/1.0 (public legal text reader)"})
            with urlopen(request, timeout=7) as response:
                raw=response.read(12_000_001)
            if len(raw)>12_000_000:
                raise ValueError("Document too large")
            parsed=parse_document(raw)
            # Reject challenge/error pages and incomplete article indexes.
            if source=="gdpr" and not all(str(n) in parsed["article"] for n in range(1,100)):
                raise ValueError("GDPR article index incomplete")
            if source=="ai" and not all(str(n) in parsed["article"] for n in (2,3,4,5,6,25,27,50,113)):
                raise ValueError("AI Act article index incomplete")
            if source=="ehds" and not all(str(n) in parsed["article"] for n in (1,2,51,53,54,66,68,69,71,73,74,105)):
                raise ValueError("EHDS article index incomplete")
            if not parsed["article"]:
                raise ValueError("No legal articles identified")
            return parsed
        except Exception as exc:
            errors.append(type(exc).__name__)
    raise ValueError("Official legal text unavailable ("+", ".join(errors)+")")

def parse_document(raw):
    soup=BeautifulSoup(raw,"html.parser")
    result={"article":{},"recital":{},"annex":{}}
    # A row often holds both the number and text of an Official Journal point.
    # Preserve the whole row as one block, avoiding duplicate nested text.
    blocks=[]
    for node in soup.find_all(["p","tr","h1","h2","h3","h4","h5","h6"]):
        if node.find_parent("tr") is not None:
            continue
        if node.name=="tr" and node.find("tr") is not None:
            continue
        if node.name=="tr":
            cells=node.find_all(["td","th"],recursive=False)
            value=normalize(node.get_text(" ",strip=True))
        else:
            cells=[]
            value=normalize(node.get_text(" ",strip=True))
        if not value:
            continue
        classes=" ".join(node.get("class",[]))
        blocks.append((value,classes,cells))
    current=None
    seen_article=False
    for value,classes,cells in blocks:
        article=re.fullmatch(r"Article\s+(\d+[a-z]?)",value,re.I)
        annex=re.fullmatch(r"ANNEX\s+([IVXLCDM]+)",value,re.I)
        # Exact stand-alone headings (not cross-references in prose).
        if article:
            n=article.group(1)
            if n not in result["article"]:
                result["article"][n]=[]
            current=("article",n)
            seen_article=True
            continue
        if annex:
            n=annex.group(1).upper()
            result["annex"].setdefault(n,[])
            current=("annex",n)
            continue
        if re.fullmatch(r"(CHAPTER|SECTION|TITLE|PART)\s+[IVXLCDM\d]+",value,re.I):
            current=None
            continue
        if not seen_article:
            # GDPR recitals are typically two-column table rows. Some
            # consolidated renderings present the marker and text in one p.
            m=re.match(r"^\((\d{1,3})\)\s+(.+)$",value)
            if m and (cells or "recital" in classes.lower() or "normal" in classes.lower()):
                number=m.group(1)
                result["recital"].setdefault(number,[]).append(m.group(2))
                current=("recital",number)
                continue
            if current and current[0]=="recital" and not re.search(r"HAVE ADOPTED|HAS ADOPTED",value,re.I):
                # Only continue a multi-paragraph recital when the markup
                # clearly identifies it as such; avoid absorbing preamble.
                if "recital" in classes.lower():
                    result["recital"][current[1]].append(value)
            continue
        if current:
            if re.match(r"^(This Regulation shall be binding in its entirety|Done at )",value,re.I):
                current=None
                continue
            result[current[0]][current[1]].append(value)
    # Do not present heading-only or duplicated navigation entries as law.
    for kind in result:
        result[kind]={n:v for n,v in result[kind].items() if v and sum(map(len,v))>20}
    return result

def excerpt(document,kind,number,paragraphs):
    blocks=document.get(kind,{}).get(number)
    if not blocks:
        return None,None
    label={"article":"Article","recital":"Recital","annex":"Annex"}[kind]+" "+number
    if kind=="article" and paragraphs:
        starts=[]
        for i,b in enumerate(blocks):
            m=re.match(r"^(\d+)\.\s",b)
            if m:
                starts.append((int(m.group(1)),i))
        if starts and len({n for n,_ in starts})==len(starts) and all(n in dict(starts) for n in paragraphs):
            sections=[]
            for j,(n,start) in enumerate(starts):
                if n in paragraphs:
                    end=starts[j+1][1] if j+1<len(starts) else len(blocks)
                    sections.append("\n\n".join(blocks[start:end]))
            label+=" — paragraph"+("s " if len(paragraphs)>1 else " ")+", ".join(map(str,paragraphs))
            return label,"\n\n…\n\n".join(sections)
        label+=" — full article (paragraph extraction unavailable)"
    return label,"\n\n".join(blocks)
