"""Fetch public listings, merge by event identity and stage static Pages files."""
import hashlib
import json
import os
import re
import shutil
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

MSK = timezone(timedelta(hours=3))
TODAY = datetime.now(MSK).date().isoformat()
LIST = 'https://hacklist.ru/'
CODE = 'https://codenrock.com/'
ZERO = 'https://web.zerohub.ru/hackathons/'
IWENTY = 'https://iwenty.ru/moskva/tema/hakaton'
FEED = Path('data/daily.json')
ALLOWED = {urlsplit(u).hostname for u in (LIST, CODE, ZERO, IWENTY)}
MONTHS = 'января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()
RU_DATE = r'(\d{1,2}) (' + '|'.join(MONTHS) + r') (20\d\d)'
HACK = re.compile(r'хакат[оа]н|hackathon|\b\w*хак\b|\w+hacks?\b', re.I)
EXCLUDE = re.compile(r'\bctf\b|game\s*jam|гейм[ -]?джем|митап|олимпиад|кейс-чемпионат|meetup|devpost', re.I)
BLOCK = re.compile(r'(?:except|excluding|not open to|ineligible|prohibited countries)[^.!?]{0,180}russia|'
                   r'\b(?:india|usa|us residents|eu residents) only\b|только (?:для )?(?:граждан|жителей) (?!рф\b|россии)|'
                   r'(?:кроме|исключая) (?:рф|росси)|(?:из россии|резиденты рф) (?:не допускаются|не могут)|'
                   r'регистрация закрыта|при[её]м заявок заверш[её]н|registration (?:is )?closed|отмен[её]н\b', re.I)


def clean(value):
    # Plain text only, including inside HTML attributes and the inline JSON block.
    value = re.sub(r'[\x00-\x1f\u202a-\u202e\u2066-\u2069]', ' ', value or '')
    return ' '.join(value.translate(str.maketrans('<>"\'', '‹›”’')).split())


def content(tag):
    return clean(tag.get_text(' ', strip=True)) if tag else ''


def link(url):
    if not re.fullmatch(r'https://[A-Za-z0-9.-]+(?:[/?#][^\s<>"\'\\]*)?', url or ''):
        return ''
    host = urlsplit(url).hostname or ''
    if host.endswith(('devpost.com', '.local')) or '.' not in host or host[-1].isdigit():
        return ''
    return url


def fetch(url):
    for _ in range(5):
        if not link(url) or urlsplit(url).hostname not in ALLOWED:
            raise ValueError('unexpected source host')
        for attempt in range(2):
            try:
                with requests.get(url, timeout=(6, 14), allow_redirects=False, stream=True,
                                  headers={'User-Agent':'HackRadar/1.0 (+https://rnva822-alt.github.io/hackradar/)'}) as r:
                    if r.is_redirect:
                        url = urljoin(url, r.headers['Location'])
                        break
                    r.raise_for_status()
                    body = bytearray()
                    for chunk in r.iter_content(65536):
                        body.extend(chunk)
                        if len(body) > 4_000_000:
                            raise ValueError('page too large')
                    return BeautifulSoup(body.decode('utf8', 'replace'), 'html.parser')
            except requests.RequestException:
                if attempt:
                    raise
                time.sleep(2)
    raise ValueError('too many redirects')


def ru_dates(text):
    return [date(int(y), MONTHS.index(m)+1, int(d)).isoformat()
            for d, m, y in re.findall(RU_DATE, text.lower())]


def title_key(title):
    return re.sub(r'[^а-яa-z0-9]', '', re.sub(r'хакатон|hackathon|20\d\d', '', title.lower().replace('ё', 'е')))


def same(a, b):
    if a['end'][:7] < b['start'][:7] or b['end'][:7] < a['start'][:7]:
        return False
    def urls(e):
        raw = [e.get('url'), e.get('apply'), (e.get('source') or [None,None])[1]]
        return {re.sub(r'^https?://(www\.)?', '', u.split('?')[0].split('#')[0].lower()).rstrip('/')
                for u in raw if u and u != ZERO}
    x, y = sorted((title_key(a['name']), title_key(b['name'])), key=len)
    return bool(urls(a) & urls(b) or (x and x == y) or (len(x)>=7 and x in y))


def event(provider, name, url, start, end, fmt, org, deadline='', audience='', description='',
          ru_proof=None, **extra):
    if not ru_proof or not link(url) or not name or not fmt:
        return
    if re.search(r'\b(?:unstop|devpost|devfolio|dorahacks|hackerearth)\.',url,re.I):
        return
    if not HACK.search(name+' '+description):
        return
    if EXCLUDE.search(name) or BLOCK.search(' '.join([name, description, audience])):
        return
    for value in (start, end, deadline):
        if value:
            date.fromisoformat(value)
    if not start or not end or end < max(start,TODAY) or (deadline and not TODAY <= deadline <= end):
        return
    if start < TODAY and not deadline:
        return
    text = (name+' '+description).lower()
    topics = [key for key, pattern in [('ai',r'\b(ai|ml|ии)\b|нейросет|машинн\w+ обучен'),
            ('data',r'data|аналитик|данны'),('design',r'дизайн|design'),('business',r'бизнес|финанс|fintech'),
            ('engineering',r'инженер|робот|hardware')] if re.search(pattern,text)]
    people = [key for key, pattern in [('school','школьни'),('college','спо|колледж'),
              ('university','студент|вуз|университет'),('open','специалист|все желающие|всех желающих')]
              if re.search(pattern,audience.lower())]
    item = dict(id='auto-'+hashlib.sha256((url+start).encode()).hexdigest()[:16],
                name=clean(name)[:145], url=url, start=start, end=end, format=fmt,
                org=clean(org or provider)[:105], art='chip' if 'ai' in topics else 'rocket',
                topics=(topics+['dev'])[:3], people=people, team='Состав по правилам события',
                audience=clean(audience)[:350] or 'Требования к участникам указаны в анонсе.',
                description=clean(description)[:420] or 'Подробности задания и порядок участия опубликованы на странице хакатона.',
                note='Карточка добавлена автоматически. Перед подачей заявки проверьте сроки и условия у организатора.',
                origin=provider, addedOn=TODAY, seen=TODAY, country='RU', geography=ru_proof)
    if fmt != 'online':
        item['city'] = 'Москва'
        item['place'] = 'Москва' if fmt=='moscow' else 'Онлайн и очный этап в Москве'
    if deadline:
        item['deadline'] = deadline
    elif not extra.get('announced'):
        item['review'] = True
    item.update(extra)
    return item


PHYSICAL = re.compile(r'\bочн|оф{1,2}лайн|гибрид|in.person|on.site|\bлично\b|финал в (?!онлайн)',re.I)
MOSCOW = re.compile(r'\bмоскв[ае]\b',re.I)
FOREIGN = re.compile(r'международн|по всему миру|любой страны|всего мира|\bснг\b|international|global|worldwide|'
                     r'казахстан|узбекистан|беларус|кыргызстан|армении|таджикистан|азербайджан|грузии', re.I)
RUSSIAN_EVENT = re.compile(r'\bвсероссийск|\bроссийск\w* (?:онлайн[- ])?хакатон|'
                           r'хакатон (?:проходит |пройд[её]т |проводится )?в россии\b|'
                           r'\b(?:сбербанк|сбер|рослесхоз|итмо|ниу вшэ|мгту им|мфти|'
                           r'университет мисис|московский политех|московск\w+ государственн\w+ университет|'
                           r'новосибирск\w+ государственн\w+ университет|фонд «сколково»|минцифры россии)\b', re.I)


def geography(fmt, evidence, url):
    # An international contest accepting Russian applicants is not a Russian event.
    # A Russian-language listing, a .ru URL or a prize in roubles is insufficient.
    if fmt in ('moscow','hybrid'):
        return 'Москва' if MOSCOW.search(evidence) and not re.search(r'московск(ой|ая) област|санкт-петербург|екатеринбург|казан[ьи]|новосибирск|минск|астан[ае]|алматы|твер[ьи]',evidence,re.I) else None
    if fmt!='online' or FOREIGN.search(evidence) or PHYSICAL.search(evidence):
        return
    match = RUSSIAN_EVENT.search(evidence)
    if match:
        return clean(match[0])


def format_ru(label, description):
    label = label.lower().strip()
    online = 'онлайн' in label or 'дистанционн' in label
    if PHYSICAL.search(label):
        if not MOSCOW.search(label) or re.search('петербург|спб|московская область|москва, [а-я]',label):
            return
        return 'hybrid' if online or 'гибрид' in label else 'moscow'
    if online and not PHYSICAL.search(description):
        return 'online'


def hacklist(card):
    url = urljoin(LIST,card.select_one('h3 a')['href'])
    p = fetch(url)
    fields = {content(t):content(t.find_next_sibling('dd')) for t in p.select('dl dt')}
    obj = next((j for j in (json.loads(s.string) for s in p.select('script[type="application/ld+json"]') if s.string)
                if isinstance(j,dict) and j.get('@type')=='Event'),None)
    if not obj or 'Формат' not in fields:
        raise ValueError('missing event data')
    if 'EventScheduled' not in obj.get('eventStatus',''):
        return
    desc = obj.get('description','')
    fmt = format_ru(fields['Формат'],desc)
    city = ((obj.get('location') or {}).get('address') or {}).get('addressLocality','')
    reg = fields.get('Регистрация','')
    if not obj.get('startDate') or not fmt or (city and city.lower() not in ('москва','онлайн','online')) or 'закрыт' in reg.lower():
        return
    dates = ru_dates(reg)
    target = link(obj.get('url'))
    if not target or 't.me/' in target:
        target = url
    return event('Hacklist',obj['name'],target,obj['startDate'][:10],(obj.get('endDate') or obj['startDate'])[:10],
                 fmt,fields.get('Организатор'),dates[-1] if dates and 'до ' in reg else '',
                 fields.get('Для кого',''),desc,
                 ru_proof=geography(fmt,' '.join([obj['name'],fields.get('Организатор',''),fields['Формат'],desc]),target),
                 source=['Анонс Hacklist',url] if target!=url else None)


def codenrock(card):
    url = urljoin(CODE,card['href'])
    p = fetch(url)
    text = content(p)
    if 'Мероприятие:' not in text:
        raise ValueError('missing dates')
    dates = ru_dates(text.split('Мероприятие:')[1][:95])
    if not dates or BLOCK.search(text):
        return
    desc = content(card.select_one('p'))
    fmt = ''
    if PHYSICAL.search(text):
        if re.search(r'(?:защита|финал|этап|офлайн) [^.!?]{0,32}\bМоскв[ае]\b',text,re.I):
            fmt = 'hybrid' if re.search('гибрид|онлайн',text,re.I) else 'moscow'
    elif re.search(r'онлайн|дистанционн',text,re.I):
        fmt = 'online'
    reg = re.search(r'Регистрация: до '+RU_DATE,text)
    official = next((link(a['href']) for a in p.select('a[href]') if 'Перейти на сайт мероприятия' in content(a)), '')
    return event('Codenrock',content(card.h3),official or url,dates[0],dates[-1],fmt,'Codenrock',
                 ru_dates(reg[0])[0] if reg else '',description=desc,
                 ru_proof=geography(fmt,content(card.h3)+' '+desc+' '+text.split('Мероприятие:')[-1].split('Codenrock Главная')[0],official or url),
                 source=['Карточка Codenrock',url] if official else None)


def zerohub(card):
    meta = content(card.select_one('.meta'))
    if not re.search(r'\b(?:россия|москва)\b',meta,re.I) or FOREIGN.search(meta):
        return
    name = content(card.h2).rstrip(' ↗')
    if not HACK.search(name):
        return
    dates = [content(t) for t in card.select('.timings strong')]
    if len(dates)!=3 or not ru_dates(dates[0]) or not ru_dates(dates[2]):
        return
    fmt = format_ru(meta,content(card.select_one('.task')))
    url = link(card.h2.a['href'])
    if not url or BLOCK.search(content(card)) or 'devpost' in str(card).lower():
        return
    reg = ru_dates(dates[1])
    deadline = reg[0] if reg and re.match(RU_DATE,dates[1]) else ''
    extra = {}
    if deadline:
        clock = re.search(r'(\d\d?:\d\d) (МСК|UTC|CET|EST)\b',dates[1])
        if clock:
            stamp = datetime.strptime(deadline+' '+clock[1],'%Y-%m-%d %H:%M')
            stamp += timedelta(hours={'МСК':0,'UTC':3,'CET':2,'EST':8}[clock[2]])
            if stamp <= datetime.now(MSK).replace(tzinfo=None):
                return
            deadline = stamp.date().isoformat()
            extra['time'] = stamp.strftime('%H:%M')
    return event('ZeroHub',name,url,ru_dates(dates[0])[0],ru_dates(dates[2])[0],fmt,urlsplit(url).hostname,
                 deadline,description=content(card.select_one('.task')), ru_proof=geography(fmt,meta+' '+name+' '+content(card.select_one('.task')),url) or
                 ('Россия' if fmt=='online' and re.search(r'Россия\s*/\s*онлайн',meta,re.I) and
                  not FOREIGN.search(content(card)) and not PHYSICAL.search(content(card)) else None),
                 source=['Подборка ZeroHub',ZERO],**extra)


def iwenty(card):
    url = urljoin(IWENTY,card['href'])
    page = fetch(url)
    data = next((v for v in (json.loads(s.string) for s in page.select('script[type="application/ld+json"]') if s.string)
                 if isinstance(v,dict) and v.get('@type')=='Event'),None)
    if not data:
        raise ValueError('missing event data')
    if not data.get('eventStatus','').endswith('EventScheduled'):
        return
    name, desc = clean(data.get('name')), clean(data.get('description'))
    evidence = name+' '+desc
    if not HACK.search(name) or EXCLUDE.search(evidence) or BLOCK.search(evidence):
        return
    mode = data.get('eventAttendanceMode','').split('/')[-1]
    location = data.get('location') or {}
    if not isinstance(location,dict):
        return
    address = location.get('address') or {}
    city = address.get('addressLocality','') if isinstance(address,dict) else ''
    # The Moscow listing also shows online qualifiers with finals in other cities.
    if mode=='OnlineEventAttendanceMode':
        if PHYSICAL.search(evidence+' '+content(card.parent)):
            return
        fmt = 'online'
    elif mode in ('OfflineEventAttendanceMode','MixedEventAttendanceMode') and city.lower()=='москва':
        fmt = 'hybrid' if mode.startswith('Mixed') else 'moscow'
        evidence += ' '+city
    else:
        return
    org = data.get('organizer') or {}
    organizer = clean(org.get('name')) if isinstance(org,dict) else ''
    proof = geography(fmt,evidence+' '+organizer,url)
    if not proof:
        return
    def local_day(value):
        stamp = datetime.fromisoformat(value.replace('Z','+00:00'))
        return (stamp.astimezone(MSK) if stamp.tzinfo else stamp).date().isoformat()
    start = local_day(data['startDate'])
    end = local_day(data.get('endDate') or data['startDate'])
    return event('Айвенти',name,url,start,end,fmt,organizer,description=desc,ru_proof=proof,review=True)


def candidates(label, url, adapter):
    page = fetch(url)
    if adapter == iwenty:
        cards = page.select('a[href^="/moskva/event/"]')
        return len(cards), [a for a in cards if HACK.search(content(a)) and not EXCLUDE.search(content(a))]
    if adapter == hacklist:
        cards = page.select('article h3 a[href^="/itevents/"]')
        return len(cards), [a.find_parent('article') for a in cards if HACK.search(content(a))
                            and format_ru(content(a.find_parent('article').span),'')
                            and (not a.find_parent('article').time or
                                 a.find_parent('article').time.get('datetime','')[:10]>=TODAY)]
    if adapter == codenrock:
        cards = page.select('a[data-testid^="contest-card-"][href^="/contests/"]')
        return len(cards), [a for a in cards if HACK.search(content(a))
                            and max(ru_dates(content(a)) or [''])>=TODAY and
                            not (re.search('Регистрация: до '+RU_DATE,content(a)) and ru_dates(content(a))[0]<TODAY)]
    cards = page.select('article.event[data-sort]')
    return len(cards), [a for a in cards if a.get('data-russia')=='not_excluded' and a.get('data-games')=='0'
                        and a['data-sort']>=TODAY and a.get('data-format') in ('online','hybrid')]


SOURCES = [('Hacklist',LIST,hacklist),('Hacklist Москва',LIST+'events/moscow/',hacklist),
           ('Hacklist онлайн',LIST+'events/online/',hacklist),('Codenrock',CODE,codenrock),
           ('ZeroHub',ZERO,zerohub),('Айвенти',IWENTY,iwenty)]


def main():
    manual = json.loads(Path('data/known.json').read_text())
    saved = json.loads(FEED.read_text())['items'] if FEED.exists() else []
    items = [e for e in saved if e.get('country')=='RU' and e.get('geography') and
             (e.get('format')=='online' or e.get('city')=='Москва') and not any(same(e,m) for m in manual)]
    added, seen, report, complete = [], set(), [], []
    for label, url, adapter in SOURCES:
        errors = count = 0
        try:
            count, cards = candidates(label,url,adapter)
            if not count:
                raise ValueError('no list markup')
            for card in cards:
                key = (label if adapter==zerohub else '',card.select_one('h3 a')['href'] if adapter==hacklist
                       else card.get('href') or card['data-sort']+content(card.h2))
                if key in seen:
                    continue
                try:
                    item = adapter(card)
                    seen.add(key)
                    if not item or any(same(item,m) for m in manual):
                        continue
                    old = next((e for e in items if same(item,e)),None)
                    if old:
                        if old['origin']==item['origin']:
                            item.update(id=old['id'],addedOn=old['addedOn'])
                            old.update(item)
                            for field in ('announced','review','apply','deadline','time','prize','cash','free'):
                                if field not in item:
                                    old.pop(field,None)
                    else:
                        items.insert(0,item)
                        added.append(item['id'])
                except Exception as err:
                    errors += 1
                    print(f'::warning::{label} item — {type(err).__name__} at line {err.__traceback__.tb_next.tb_lineno if err.__traceback__.tb_next else err.__traceback__.tb_lineno}')
            if not errors or errors<len(cards):
                complete.append(label)
        except Exception as err:
            errors += 1
            print(f'::warning::{label} — {type(err).__name__}')
        report.append(f'- {label} · карточек в списке {count} · ошибок {errors}')
    if not complete:
        raise RuntimeError('All sources failed. Keeping the previous site.')
    # Keep bookmarks and past events. A stale listing must not promise registration.
    for item in items:
        if item['seen'] != TODAY and item['end'] >= TODAY:
            item.update(review=True)
            item.pop('apply',None)
    scan = datetime.now(MSK).isoformat(timespec='minutes')
    result = dict(scanned=scan, sources=len(SOURCES), successful=len(complete),
                  added=len(added),items=items)
    html = Path('index.html').read_text()
    payload = json.dumps(result,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
    start = html.index('<script id="radar-data" type="application/json">') + len('<script id="radar-data" type="application/json">')
    end = html.index('</script>',start)
    target = Path('_site')
    target.mkdir(exist_ok=True)
    (target/'index.html').write_text(html[:start]+payload+html[end:])
    for file in ('latest.html','new.html','available.html'):
        shutil.copyfile(file,target/file)
    FEED.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    summary = '\n'.join([f'## HackRadar · {scan}',*report,f'Добавлено {len(added)} · сохранено автоматических карточек {len(items)}'])
    print(summary)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        Path(os.environ['GITHUB_STEP_SUMMARY']).write_text(summary+'\n')


if __name__ == '__main__':
    main()
