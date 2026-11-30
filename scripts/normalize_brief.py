"""형식이 조금 어긋난 웹 JSON을 sea-pulse-brief/v1 형식으로 정리한다.

sync_drive.py가 형식 검사에 실패한 파일에만 적용한다(이미 맞는 파일은 손대지 않음).
내용(문장)은 바꾸지 않고, 칸 이름·구조만 맞춘다. 고친 내용은 notes 목록으로 돌려준다.

처리하는 경우
- 스키마에 없는 최상위 칸 → 공개본에서 제외(이름만 internal_notes에 기록)
- 다른 칸 이름: executive_pulse→pulse, cutoff→observation_cutoff, watch→watch_next,
  monitor의 signal→status, next→next_trigger, sources의 source_id/published_at
- 본문이 '소제목 + 마크다운 글' 덩어리인 경우(sections=[{heading,text}] 또는
  publication.subscriber_sections=[{heading, body_markdown}]) → 국가·ASEAN·주제·일정 항목으로 나눔
- 출처 제목에 '매체 · 날짜 · 제목'이 한 줄로 들어간 경우 → 칸별로 나눔
- 형식이 틀린 게재일(예: 2026-11) → 비움
- 임시 이슈 ID(mon-1, chron-01, 숫자 등) → 비움 / 일정성 크로놀로지는 한 묶음으로
- ASEAN 칸에 들어간 디지털·AI 항목 → 디지털·AI 워치
- 작업 과정 문장(연구자판에 남겼다 등)·편집 기록 단락 → 공개본에서 빼고 internal_notes로
"""
import datetime
import json
import re

CC = {'인도네시아': 'ID', '말레이시아': 'MY', '필리핀': 'PH', '태국': 'TH', '베트남': 'VN', '미얀마': 'MM',
      '캄보디아': 'KH', '싱가포르': 'SG', '라오스': 'LA', '브루나이': 'BN', '동티모르': 'TL'}
ORDER = list(CC)  # v6.7 country_order
WD = '월화수목금토일'
ST = {'UP': 'UP', 'CONT': 'CONTINUITY', 'CONTINUITY': 'CONTINUITY', 'DOWN': 'DOWN', 'NEW': 'NEW',
      'WATCH': 'WATCH', 'NEAR': 'WATCH', 'IMPLEMENTED': 'IMPLEMENTED'}
TOP = ['schema', 'date', 'weekday', 'title', 'edition', 'editor', 'observation_cutoff', 'headline', 'pulse',
       'monitor', 'sections', 'chronology', 'bottom_line', 'watch_next', 'verification_notes', 'sources',
       'internal_notes', '_public_edits', 'new_terms']
LISTS = ('pulse', 'monitor', 'sections', 'chronology', 'bottom_line', 'watch_next', 'verification_notes', 'sources')
ID_RE = re.compile(r'^[a-z0-9]+(-[a-z0-9]+)*$')
JUNK_ID = re.compile(r'^(mon|chron|issue|item)-?\d+$|^\d+$|^(ai|asean|misc)$')
DASH = re.compile(r'\s+[—–]\s+|\s+-\s+')
# 공개본에 남으면 안 되는 작업 과정 표현(문장 단위로 뺌)
PROCESS = re.compile(r'연구자판|연구자 ?Markdown|연구자 기록|편집자 로그|Sources ?CSV|Review ?Queue|전일판에서|이 판에(는|서)')


def _weekday(d):
    return WD[datetime.date.fromisoformat(d).weekday()]


def _split_head(h):
    parts = DASH.split(h, maxsplit=1)
    return parts[0].strip(), (parts[1].strip() if len(parts) > 1 else None)


def _table(lines):
    rows = [[c.strip() for c in r.strip().strip('|').split('|')]
            for r in lines if r.strip().startswith('|') and not re.match(r'^\|\s*:?-', r.strip())]
    return rows[0], rows[1:]


def _blocks(md):
    """마크다운 글 → (단락들, 다음 확인점, 포인트, 표)"""
    paras, label, nc, pt, table = [], None, None, None, None
    for ch in [c.strip() for c in re.split(r'\n\s*\n', md or '') if c.strip()]:
        if ch.startswith('#'):
            label = ch.lstrip('#').strip()
            continue
        m = re.match(r'\*\*다음 확인점\*\*\s*(.*)', ch, re.S)
        if m:
            nc = m.group(1).strip()
            continue
        m = re.match(r'\*\*포인트\*\*\s*(.*)', ch, re.S)
        if m:
            pt = m.group(1).strip()
            continue
        lines = ch.splitlines()
        if len(lines) > 1 and all(re.match(r'^\s*([-*]|\d+\.)\s+', l) for l in lines):   # 목록 → 한 줄씩 단락으로
            for l in lines:
                l = re.sub(r'^\s*([-*]|\d+\.)\s+', '', l).strip()
                m = re.match(r'^\*\*(.+?)\*\*\s*(.*)$', l)
                paras.append({'label': m.group(1).strip(), 'text': m.group(2).strip()} if m and m.group(2) else {'label': label, 'text': l})
            label = None
            continue
        if lines[0].strip().startswith('|') or (len(lines) > 1 and lines[1].strip().startswith('|')):
            cap = None
            if not lines[0].strip().startswith('|'):
                cap = re.sub(r'\*\*', '', lines[0]).strip()
                lines = lines[1:]
            cols, rows = _table(lines)
            table = {'title': cap or label, 'columns': cols, 'rows': rows}
            label = None
            continue
        if re.fullmatch(r'\*\*[^*]+\*\*', ch):          # 굵은 한 줄만 있으면 다음 단락의 소제목
            label = ch.strip('*').strip()
            continue
        m = re.match(r'^(?:\d+\.\s*)?\*\*(.+?)\*\*\s+(.*)$', ch, re.S)
        if m and len(m.group(1)) <= 40:
            paras.append({'label': m.group(1).strip(), 'text': m.group(2).strip()})
        else:
            paras.append({'label': label, 'text': ch})
            label = None
    return paras, nc, pt, table


def _sec(type_, title, md, countries, heading=None, lede=None):
    p, nc, pt, t = _blocks(md)
    return {'type': type_, 'heading': heading, 'title': title, 'lede': lede, 'countries': countries,
            'issue_ids': [], 'update': None, 'paragraphs': p, 'table': t, 'point': pt, 'next_check': nc}


def _from_markdown(secs, notes):
    out = {'pulse': [], 'monitor': [], 'sections': [], 'chronology': [], 'bottom_line': [], 'watch_next': []}
    rest = []
    for s in secs:
        h = (s.get('heading') or '').strip()
        md = s.get('text') or s.get('body_markdown') or ''
        base, sub = _split_head(h)
        if re.match(r'(executive|today.?s)\s*pulse', h, re.I):
            out['pulse'] = [x.strip() for x in re.split(r'\n\s*\n', md) if x.strip()]
        elif re.search(r'SEA Pulse Monitor', h, re.I) and md.lstrip().startswith('|'):
            _, rows = _table(md.splitlines())
            for r in rows:
                r += [''] * (4 - len(r))
                st = ST.get(r[1].strip().upper())
                out['monitor'].append({'issue_id': None, 'issue': r[0], 'status': st,
                                       'status_label': None if st else (r[1] or None), 'level': None,
                                       'stage': r[2] or None, 'delta': None, 'next_trigger': r[3] or None,
                                       'period': None, 'economic_signal': None})
        elif base in CC:
            out['sections'].append(_sec('country', base, md, [CC[base]], lede=sub))
        elif re.search(r'deep\s*dive|심층', h, re.I):
            c = next((CC[k] for k in CC if k in h), None)
            out['sections'].append(_sec('deep_dive', h, md, [c] if c else []))
        elif h.upper().startswith('ASEAN'):
            rest.append(_sec('asean', sub or 'ASEAN과 대외관계', md, []))
        elif re.search(r'디지털|\bAI\b', h):
            rest.append(_sec('theme', sub, md, [], heading='디지털·AI 워치'))
        elif re.search(r'초점|포커스|focus|lens', h, re.I):
            rest.append(_sec('theme', None, md, [], heading=h))
        elif re.search(r'chronology|크로놀로지|일지', h, re.I):
            _, rows = _table(md.splitlines()) if '|' in md else (None, [])
            ev = []
            for r in rows:
                if len(r) >= 4:
                    ev.append({'date': r[0], 'text': f'{r[1]} — {r[2]}', 'note': r[3] or None})
                elif len(r) == 3:
                    ev.append({'date': r[0], 'text': r[1], 'note': r[2] or None})
                elif len(r) == 2:
                    ev.append({'date': r[0], 'text': r[1], 'note': None})
            out['chronology'] = [{'issue_id': None, 'issue': None, 'status': None, 'events': ev}] if ev else []
        elif re.search(r'what to watch|다음에 볼|watch', h, re.I):
            out['watch_next'] = [re.sub(r'^\s*(\d+\.|[-*])\s*', '', l).strip()
                                 for l in md.splitlines() if re.match(r'^\s*(\d+\.|[-*])\s+', l)]
        elif re.search(r'bottom line', h, re.I):
            out['bottom_line'] = [x.strip() for x in re.split(r'\n\s*\n', re.split(r'\n#+\s*주요 출처', md)[0]) if x.strip()]
        elif re.search(r'^(sources|출처|주요 출처)', h, re.I):
            pass
        else:
            rest.append(_sec('theme', h, md, []))
            if not re.search(r'monitor|상태판', h, re.I):
                notes.append(f'정해진 자리가 없는 소제목 "{h}"는 주제 블록으로 둠')
    out['sections'] += rest
    return out


def _sources(src, notes):
    out = []
    for s in src or []:
        if isinstance(s, str):
            out.append({'id': None, 'publisher': None, 'title': None, 'date': None, 'url': None, 'text': s})
            continue
        sid = s.get('id') or s.get('source_id')
        pub = s.get('publisher')
        date = s.get('date') or s.get('published_at')
        title = s.get('title')
        if title and not pub and title.count(' · ') >= 2:
            pub, date, title = [x.strip() for x in title.split(' · ', 2)]
        if date and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(date)):
            notes.append(f'{sid} 게재일 "{date}"는 YYYY-MM-DD가 아니라 비움')
            date = None
        out.append({'id': sid, 'publisher': pub, 'title': title, 'date': date, 'url': s.get('url'),
                    'text': None if (title or pub) else s.get('text')})
    return out


def _scrub(b, notes):
    """공개 문장에서 작업 과정 문장을 빼고 internal_notes로 옮김"""
    moved = []

    def fix(t):
        if not isinstance(t, str) or not PROCESS.search(t):
            return t
        keep = []
        for sent in re.split(r'(?<=[.?!다])\s+', t):
            (moved if PROCESS.search(sent) else keep).append(sent)
        return ' '.join(keep).strip()

    for k in ('pulse', 'bottom_line', 'watch_next'):
        b[k] = [x for x in (fix(t) for t in b.get(k, [])) if x]
    for s in b.get('sections', []):
        for f in ('lede', 'point', 'next_check'):
            s[f] = fix(s.get(f)) or None
        ps = []
        for p in s.get('paragraphs', []):
            if re.search(r'ISEAS|논쟁자료|검토 자료|편집 기록', p.get('label') or ''):
                moved.append(f"[{s.get('title')}/{p['label']}] {p['text']}")
                continue
            p['text'] = fix(p['text'])
            if p['text']:
                ps.append(p)
        s['paragraphs'] = ps
    if moved:
        b.setdefault('internal_notes', []).extend(moved)
        notes.append(f'작업 과정 문장·편집 기록 {len(moved)}건을 공개본에서 빼고 비공개로 옮김')


def normalize(b, file_date):
    """b: 읽은 JSON(dict), file_date: 파일명 날짜. (정리된 dict, 고친 내용 목록)을 돌려줌"""
    notes = []
    b = dict(b)
    from_research = False
    # 11/13형: publication / researcher 구조
    if isinstance(b.get('publication'), dict) and b['publication'].get('subscriber_sections'):
        b['sections'] = b['publication']['subscriber_sections']
        if not b.get('sources') and isinstance(b.get('researcher'), dict):
            b['sources'] = b['researcher'].get('sources', [])
        from_research = True
        notes.append('연구용 구조화 JSON에서 구독자판 본문과 출처만 가져옴')
    b['date'] = b.get('date') or b.get('edition_date') or file_date
    if b.get('sections') and all(isinstance(s, dict) and 'type' not in s for s in b['sections']):
        body = _from_markdown(b['sections'], notes)
        notes.append('본문이 소제목+마크다운 형식이라 항목별로 나눔')
        for k, v in body.items():
            if v or k == 'sections':
                b[k] = v
    # 다른 칸 이름
    for old, new in (('executive_pulse', 'pulse'), ('cutoff', 'observation_cutoff'),
                     ('observation_cutoff_local', 'observation_cutoff'), ('watch', 'watch_next'),
                     ('what_to_watch', 'watch_next')):
        if old in b and not b.get(new):
            b[new] = b.pop(old)
            notes.append(f'{old} → {new}')
    if isinstance(b.get('pulse'), str):
        b['pulse'] = [x.strip() for x in re.split(r'\n\s*\n', b['pulse']) if x.strip()]
    b['weekday'] = b.get('weekday') if b.get('weekday') in list(WD) else _weekday(b['date'])
    b['title'] = '동남아 데일리 브리프'
    b['edition'] = 'SERIES Daily 구독자판'
    b['editor'] = b.get('editor') or '김형종'
    b.setdefault('headline', None)
    # Monitor
    mons = []
    for m in b.get('monitor') or []:
        m = dict(m)
        if 'signal' in m:
            m['status'] = m.pop('signal')
        if 'next' in m:
            m['next_trigger'] = m.pop('next')
        raw = str(m.get('status') or '').upper()
        m['status'] = ST.get(raw)
        if raw and not m['status']:
            m['status_label'] = raw
        iid = m.get('issue_id')
        if iid and (JUNK_ID.match(str(iid)) or not ID_RE.match(str(iid))):
            m['issue_id'] = None
        m = {k: m.get(k) for k in ('issue_id', 'issue', 'status', 'status_label', 'level', 'stage', 'delta',
                                     'next_trigger', 'period', 'economic_signal')}
        if m['level'] not in ('red', 'orange', 'yellow', 'green'):
            m['level'] = None
        if m.get('issue'):
            mons.append(m)
    b['monitor'] = mons
    # 크로놀로지: 임시 ID만 있으면 일정 한 묶음으로
    ch = b.get('chronology') or []
    if ch and all(c.get('issue_id') and (JUNK_ID.match(str(c['issue_id'])) or not ID_RE.match(str(c['issue_id']))) for c in ch):
        b['chronology'] = [{'issue_id': None, 'issue': None, 'status': None,
                            'events': [e for c in ch for e in c.get('events', [])]}]
        notes.append('크로놀로지의 임시 이슈 ID를 없애고 일정 한 묶음으로 합침')
    # 섹션 정리
    secs = []
    for s in b.get('sections') or []:
        if s.get('type') == 'asean' and re.search(r'디지털|\bAI\b', s.get('title') or ''):
            s['type'], s['heading'] = 'theme', '디지털·AI 워치'
            s['title'] = _split_head(s['title'])[1]
            notes.append('ASEAN 칸의 디지털·AI 항목을 디지털·AI 워치로 옮김')
        if s.get('type') in ('asean', 'theme') and len(s.get('countries') or []) >= 10:
            s['countries'] = []
        s['issue_ids'] = [i for i in (s.get('issue_ids') or []) if ID_RE.match(str(i)) and not JUNK_ID.match(str(i))]
        secs.append(s)
    cs = sorted([s for s in secs if s.get('type') == 'country' and s.get('title') in ORDER],
                key=lambda s: ORDER.index(s['title']))
    it = iter(cs)
    b['sections'] = [next(it) if (s.get('type') == 'country' and s.get('title') in ORDER) else s for s in secs]
    b['sources'] = _sources(b.get('sources'), notes)
    if from_research:   # 연구용 출처 목록에는 본문에 안 쓴 출처(검증 중 단서 등)도 있으므로 인용된 것만 남김
        txt = json.dumps({k: b.get(k) for k in ('pulse', 'monitor', 'sections', 'chronology', 'bottom_line', 'watch_next')}, ensure_ascii=False)
        cited = set()
        for grp in re.findall(r'\[(S[^\]]*)\]', txt):
            for a, z in re.findall(r'S(\d{2,3})(?:[–-]S?(\d{2,3}))?', grp):
                cited.update(range(int(a), int(z or a) + 1))
        n0 = len(b['sources'])
        b['sources'] = [s for s in b['sources'] if s['id'] and re.fullmatch(r'S\d+', s['id']) and int(s['id'][1:]) in cited]
        notes.append(f'연구용 출처 {n0}개 중 본문에 인용된 {len(b["sources"])}개만 공개')
    _scrub(b, notes)
    extra = [k for k in b if k not in TOP]
    if extra:
        b.setdefault('internal_notes', []).append('원본의 추가 칸(공개 안 함): ' + ', '.join(extra))
        notes.append('스키마에 없는 칸 제외: ' + ', '.join(extra))
    out = {k: b[k] for k in TOP if k in b}
    for k in LISTS:
        out[k] = out.get(k) or []
    out['schema'] = 'sea-pulse-brief/v1'
    out.setdefault('observation_cutoff', None)
    return out, notes


def missing_content(b):
    """정리 후에도 본문이 비어 게시할 수 없는 경우의 이유(없으면 None)"""
    lack = []
    if not b.get('sections'):
        lack.append('국가·ASEAN 본문')
    if not b.get('sources'):
        lack.append('출처')
    return ' · '.join(lack) + ' 없음' if lack else None
