"""Retrieve names/aliases only. Descriptions must not masquerade as place names."""
from travel_agent.poi_identity import poi_identity

import math
import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher

# "Brand - Branch", "Brand – Branch", "Brand (Branch)": the head is the chain name.
BRANCH_SEPARATOR=re.compile(r'\s+[-–—|]\s+|\s*\(')
# Leading words that describe the venue type in a question, not its name.
DESCRIPTORS=('cua hang','chi nhanh','co so','quan','tiem','ks','khach san')
# City words users append to a name; the snapshot covers one city.
CITY_WORDS=('thanh pho ho chi minh','tp ho chi minh','ho chi minh','tp hcm','tphcm','hcm','sai gon','saigon')
FUZZY_TOKEN=.8
HEAD_EXACT=.99
LOCATION_BONUS=.3
TOUR_GUIDE_EXCLUDED_CATEGORIES = frozenset({'convenience_store', 'convenience_food_store'})


def tour_guide_records(records):
    """Return POIs eligible for Tour Guide from wrapped or bare records."""
    return [record for record in records
            if record.get('poi', record).get('category') not in TOUR_GUIDE_EXCLUDED_CATEGORIES]


def normalize(value):
    value=unicodedata.normalize('NFD',str(value or '').casefold().replace('đ','d'))
    return ' '.join(re.findall(r'[a-z0-9]+',''.join(c for c in value if not unicodedata.combining(c))))


# Words that say what kind of place, which city, or what is asked, not which place.
# A query form made only of these cannot show that a name is covered.
GENERIC_TOKENS=set(normalize(' '.join((*DESCRIPTORS,*CITY_WORDS,
    'hotel hostel homestay apartment resort nha hang quan an cafe ca phe coffee cua hang sieu thi cho chua '
    'bao tang cong vien nha tho dinh den mieu khu du lich trung tam thuong mai tttm mall plaza tiem banh '
    'shop store the and'))).split())


def names(poi):
    aliases=poi.get('aliases') or []
    if isinstance(aliases,str):aliases=[aliases]
    return [poi.get('canonical_name',''),*[a for a in aliases if isinstance(a,str)]]


def address_of(poi):
    return poi.get('address') or ', '.join(dict.fromkeys(
        poi[key] for key in ('street_address', 'ward', 'district', 'city') if poi.get(key)
    ))


# Words that describe an address part, not which street or area it is.
ADDRESS_WORDS={'duong','d','pho','so','hem','ngo','phuong','p','quan','q','huyen','xa','thi','tran','tp','thanh',
               'tinh','toa','nha','tang','lau','viet','nam','vietnam','o','tai'}
# Relative hints ("near X") name a nearby landmark, not the place's own address.
# Matched on accented text: "Cảnh" in a street name is not "cạnh" (next to).
RELATIVE_HINT=re.compile(r'(?<!\w)(gần|cạnh|đối diện|phía sau|phía trước|khu vực|quanh|near|opposite|next to|'
                         r'behind|around)(?!\w)')


def location_conflict(poi,location_hint):
    """True when the hint names a street or area that the record's address and name lack.

    Only distinctive words count: house numbers, address-part words and city-level
    names are ignored, and relative hints are never checked."""
    hint=normalize(location_hint)
    if not hint or RELATIVE_HINT.search(unicodedata.normalize('NFC',str(location_hint).casefold())):return False
    hint=re.sub(r'(?<!phuong) ('+'|'.join(CITY_WORDS)+r')(?= )',' ',f' {hint} ')
    words={w for w in hint.split() if w not in ADDRESS_WORDS and not any(c.isdigit() for c in w)}
    if not words:return False
    text=set(normalize(' '.join(filter(None,(address_of(poi),poi.get('ward'),poi.get('district'),
                                               poi.get('city'),*names(poi))))).split())
    if not words<=text:return True
    # Same street: a leading house number ("117 Nguyễn Đức Cảnh") must also agree.
    house=re.match(r'\s*(?:số\s+)?(\d[\w/–-]*)\s+\D',str(location_hint),re.IGNORECASE)
    return bool(house) and not set(normalize(house.group(1)).split())&text


def name_forms(poi):
    """Normalized names with a flag: True for the full name/alias, False for a chain head."""
    forms={}
    for name in names(poi):
        variants=[name]+([name.replace('+',' plus ')] if '+' in name else [])
        for variant in variants:
            if full:=normalize(variant):forms[full]=True
            head=BRANCH_SEPARATOR.split(variant)[0]
            if head!=variant and (head:=normalize(head)):forms.setdefault(head,False)
    return forms


def evidence_forms(poi):
    """(words of a name or alias, words of its chain head) pairs. The head of
    "Brand - Street" is "Brand"; a name without a branch part is its own head."""
    out=[]
    for name in names(poi):
        for variant in [name]+([name.replace('+',' plus ')] if '+' in name else []):
            if not (full:=normalize(variant)):continue
            head=BRANCH_SEPARATOR.split(variant)[0]
            out.append((set(full.split()),set((normalize(head) if head!=variant else full).split())))
    return out


def similar_tokens(token,vocab):
    if len(token)<4:return {token}
    return {token}|{t for t in vocab if len(t)>=4 and abs(len(t)-len(token))<=3
                    and SequenceMatcher(None,token,t).ratio()>=FUZZY_TOKEN}


def strip_generic(query):
    """The query without leading type words (khách sạn, quán) and city words (Sài Gòn)."""
    stripped=f' {query} '
    for word in DESCRIPTORS:
        if stripped.startswith(f' {word} '):stripped=stripped[len(word)+1:]
    for word in CITY_WORDS:stripped=stripped.replace(f' {word} ',' ')
    return ' '.join(stripped.split())


def query_forms(query,vocab):
    """The query plus variants without type/city words and with split tokens joined."""
    forms=[query]
    if (stripped:=strip_generic(query)) and stripped!=query:forms.append(stripped)
    for form in list(forms):
        tokens=form.split()
        # Runs of 1-2 character tokens are usually a split code: "k f c", "a 25".
        joined=re.sub(r'\b(\w{1,2}(?: \w{1,2}\b)+)',lambda m:m.group(1).replace(' ',''),form)
        if any(t in vocab for t in joined.split() if t not in tokens):forms.append(joined)
        # "family mart" -> "familymart" only when that creates a (near-)known name token.
        for i in range(len(tokens)-1):
            token=tokens[i]+tokens[i+1]
            if token in vocab or len(similar_tokens(token,vocab))>1:
                forms.append(' '.join(tokens[:i]+[token]+tokens[i+2:]))
    return list(dict.fromkeys(forms))


def rank_names(records,query,*,location_hint=None):
    """All plausible name matches, best first, each with name_score in [0, 1].

    covers: the query, or the query without type/city words, has a distinctive word;
    every one of its words is in the candidate's name or alias, exactly or as a typo (4+
    letters, same first letter, at most one letter longer or shorter); and a distinctive
    word lands in the chain head, so a street in "Brand - Street" cannot anchor a match.
    A joined form ("silver land" -> "silverland") counts only when it matches exactly.
    mutual: covers, and the chain head has no distinctive word the query lacks.
    exact: the query equals the candidate's full name or an alias."""
    q=normalize(query)
    if not q:return []
    unique={}
    for record in records:
        p=record.get('poi',record)
        if poi_identity(p) and p.get('canonical_name'):unique.setdefault(poi_identity(p),p)
    forms={identity:name_forms(p) for identity,p in unique.items()}
    freq=Counter(t for f in forms.values() for t in {t for n in f for t in n.split()})
    vocab=set(freq);total=len(unique)
    queries=[]
    base={q,strip_generic(q)}
    for form in query_forms(q,vocab):
        tokens=form.split()
        weights={t:math.log(1+(total+1)/(freq[t]+1)) for t in tokens}
        queries.append((form,form.replace(' ',''),tokens,weights,sum(weights.values()),
                        {t:similar_tokens(t,vocab) for t in tokens},bool(set(tokens)-GENERIC_TOKENS),
                        {t:({t} if form not in base else
                            {s for s in similar_tokens(t,vocab) if s[:1]==t[:1] and abs(len(s)-len(t))<=1})
                         for t in tokens}))
    # "ở Sài Gòn" names the whole city and cannot rank branches; "Phường Sài Gòn" can.
    hint=re.sub(r'(?<!phuong) ('+'|'.join(CITY_WORDS)+r')(?= )',' ',f' {normalize(location_hint)} ')
    location_tokens=set(hint.split())
    addresses={}
    if location_tokens:
        addresses={identity:set(normalize(' '.join(filter(None,(address_of(p),p.get('ward'),p.get('district'),p.get('city'))))).split())
                   for identity,p in unique.items()}
        # Rare address tokens ("11bis", "khai") discriminate; "nguyen", "minh" do not.
        address_freq=Counter(t for tokens in addresses.values() for t in tokens)
        location_weights={t:math.log(1+(total+1)/(address_freq[t]+1)) for t in location_tokens}
    candidates=[]
    for identity,p in unique.items():
        best=0;covers=exact=mutual=False
        proof=evidence_forms(p)
        for form,compact,tokens,weights,weight_sum,similar,distinctive,evidence in queries:
            for n,full in forms[identity].items():
                name_tokens=set(n.split());name_compact=n.replace(' ','')
                if compact==name_compact:
                    best=max(best,1.0 if full else HEAD_EXACT)
                    covers=covers or distinctive;mutual=mutual or distinctive;exact=exact or full
                    continue
                if len(compact) >= 5 and compact in name_compact and not set(tokens) & name_tokens:
                    # Retain joined queries for identity review without treating a substring as proof.
                    best = max(best, .65)
                matched=[t for t in tokens if similar[t]&name_tokens]
                if distinctive and not mutual:
                    for words,head in proof:
                        if all(evidence[t]&words for t in tokens) and \
                                any(evidence[t]&head for t in tokens if t not in GENERIC_TOKENS):
                            covers=True
                            hit=set().union(*(evidence[t] for t in tokens))
                            mutual=mutual or not (head-GENERIC_TOKENS)-hit
                similarity=max(SequenceMatcher(None,form,n).ratio(),
                               SequenceMatcher(None,compact,name_compact).ratio())
                # Fuzzy typos can participate; entirely unrelated zero-overlap tails cannot.
                if not matched and similarity<.7:continue
                coverage=sum(weights[t] for t in matched)/weight_sum
                best=max(best,min(.65*coverage+.35*similarity,HEAD_EXACT))
        if best>=.3:candidates.append({'poi':p,'name_score':round(best,6),'covers':covers,'mutual':mutual,
                                       'exact':exact})
    def rank(candidate):
        p=candidate['poi']
        score=candidate['name_score']
        if location_tokens:
            found=location_tokens&addresses[poi_identity(p)]
            score+=LOCATION_BONUS*sum(location_weights[t] for t in found)/sum(location_weights.values())
        return -score,poi_identity(p)
    candidates.sort(key=rank)
    return candidates


def retrieve_names(records,query,limit=10,*,location_hint=None):
    return rank_names(records,query,location_hint=location_hint)[:limit]
