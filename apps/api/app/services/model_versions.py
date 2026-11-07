"""Official-source version discovery, durable alerts and a multi-worker lease.

No model inference, paid search, credentials, weight downloads or config writes.
Candidates are NOT compatibility/availability/upgrade approvals.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
import logging
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from uuid import uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.model_version import ModelVersionNotice, ModelVersionPreference, ModelVersionRun, ModelVersionState

UTC = timezone.utc
CST = timezone(timedelta(hours=8))
log = logging.getLogger(__name__)
MAX_BODY = 3 * 1024 * 1024
OFFICIAL_HOSTS = {'huggingface.co', 'developers.openai.com', 'api-docs.deepseek.com'}


def utcnow():
    return datetime.now(UTC)


def aware(value):
    return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


def iso(value):
    return aware(value).isoformat() if value else None


def schedule(now):
    """Most recent and next 1st/15th at 09:00 Asia/Shanghai (no tzdata dependency)."""
    local = now.astimezone(CST)
    slots = []
    for offset in (-1, 0, 1):
        month_index = local.year * 12 + local.month - 1 + offset
        year, month = divmod(month_index, 12)
        for day in (1, 15):
            slots.append(datetime(year, month + 1, day, 9, tzinfo=CST))
    return max(s for s in slots if s <= local).astimezone(UTC), min(s for s in slots if s > local).astimezone(UTC)


def inventory(settings):
    """Configured identities, not guesses about models hidden behind an agent alias."""
    specs = [
        ('review', settings.review_intelligence_model_id, '评论提取', 'qwen', 'ollama'),
        ('embedding', settings.review_rag_embedding_model, 'RAG 向量', 'embedding', 'ollama'),
        ('deepseek', settings.deepseek_model_id, '云端文本分析', 'deepseek', 'cloud'),
        ('deepseek-flash', settings.deepseek_flash_model_id, '云端快速分析', 'deepseek', 'cloud'),
        ('cloud-text', settings.ephone_model_id, '云端文本 / 视觉', 'gpt', 'cloud'),
        ('image', 'gpt-image-2', '生图 / 扩图 / 局部修改', 'gpt-image', 'cloud'),
        ('flux', 'FLUX2', '本地生图', 'flux', 'local'),
        ('ltx', 'LTX2.3', '本地视频', 'ltx', 'local'),
        ('hermes', settings.hermes_agent_model, 'Hermes 智能体', 'unknown', 'alias'),
    ]
    items = []
    for key, model, module, family, runtime in specs:
        if not model:
            continue
        # Do not misclassify a custom non-Qwen/GPT model configured in these slots.
        lower = model.lower()
        if family in {'qwen', 'embedding'} and not lower.startswith('qwen'):
            family = 'unknown'
        if family == 'gpt' and not lower.startswith('gpt-'):
            family = 'unknown'
        if family == 'deepseek' and not lower.startswith('deepseek'):
            family = 'unknown'
        items.append(dict(key=key, current_model=model[:200], module=module, family=family, runtime=runtime))
    return items


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def official_get(url, timeout):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.hostname not in OFFICIAL_HOSTS or parsed.username or parsed.password or parsed.port:
        raise ValueError('untrusted source')
    # All targets are fixed public official hosts; no admin-supplied arbitrary URL.
    # Honor an operator's HTTPS proxy for overseas official sites. Unlike LAN
    # telemetry, Internet metadata must not forcibly bypass the configured proxy.
    opener = build_opener(NoRedirect())
    with opener.open(Request(url, headers={'Accept': 'application/json,text/html', 'User-Agent': 'Leping-ModelVersionMonitor/1.0'}), timeout=timeout) as response:
        body = response.read(MAX_BODY + 1)
    if len(body) > MAX_BODY:
        raise ValueError('response too large')
    return body.decode('utf-8')


class VisibleText(HTMLParser):
    def __init__(self, skip_tables=False):
        super().__init__()
        self.parts = []
        self.hidden = 0
        self.skipped = {'script', 'style'} | ({'table'} if skip_tables else set())

    def handle_starttag(self, tag, attrs):
        if tag in self.skipped:
            self.hidden += 1
        if tag in {'h1', 'h2', 'h3', 'p', 'li', 'tr', 'br'}:
            self.parts.append('\n')
        if tag in {'td', 'th'}:
            self.parts.append(' ')

    def handle_endtag(self, tag):
        if tag in {'h1', 'h2', 'h3', 'p', 'li', 'tr'}:
            self.parts.append('\n')
        if tag in self.skipped:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def visible_text(html, skip_tables=False):
    parser = VisibleText(skip_tables)
    parser.feed(html)
    return '\n'.join(re.sub(r'\s+', ' ', line).strip() for line in ''.join(parser.parts).splitlines() if line.strip())


class AnnouncementTables(HTMLParser):
    """Retirement column context, without matching replacement-model columns."""
    def __init__(self):
        super().__init__()
        self.tables, self.rows, self.row, self.cell = [], None, None, None

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self.rows = []
        elif tag == 'tr' and self.rows is not None:
            self.row = []
        elif tag in {'td', 'th'} and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in {'td', 'th'} and self.cell is not None:
            self.row.append(' '.join(''.join(self.cell).split()))
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == 'table' and self.rows is not None:
            self.tables.append(self.rows)
            self.rows = None


def retirement_rows(html, model):
    parser = AnnouncementTables()
    parser.feed(html)
    matches = []
    exact = r'(?<![\w.-])' + re.escape(model) + r'(?![\w.-])'
    for rows in parser.tables:
        if not rows:
            continue
        headers = rows[0]
        if not re.search(r'deprecat|shutdown|shut down|retir', ' '.join(headers), re.I):
            continue
        columns = [i for i, h in enumerate(headers) if re.search(r'\bmodels?\b', h, re.I) and not re.search(r'replac|recommend|migrat|new', h, re.I)]
        if len(columns) != 1:
            continue
        index = columns[0]
        for row in rows[1:]:
            if len(row) == len(headers) and re.search(exact, row[index], re.I):
                matches.append(' | '.join(f'{h}: {cell}' for h, cell in zip(headers, row)))
    return matches


def version(value, family):
    patterns = {
        'qwen': r'qwen[- ]?(\d+(?:\.\d+)*)',
        'embedding': r'qwen[- ]?(\d+(?:\.\d+)*)[- ]embedding',
        'gpt': r'gpt[- ](\d+(?:\.\d+)*)',
        'gpt-image': r'gpt[- ]image[- ](\d+(?:\.\d+)*)',
        'deepseek': r'deepseek[- ]v?(\d+(?:\.\d+)*)',
        'flux': r'flux[. -]?(\d+(?:\.\d+)*)',
        'ltx': r'ltx[. -]?(\d+(?:\.\d+)*)',
    }
    match = re.search(patterns.get(family, r'(?!)'), value, re.I)
    if not match:
        return None
    parts = tuple(int(x) for x in match.group(1).split('.'))
    return parts + (0,) * (4 - len(parts))


def source_urls(item):
    family = item['family']
    if family in {'qwen', 'embedding', 'flux', 'ltx'}:
        author, search = {'qwen': ('Qwen', 'Qwen'), 'embedding': ('Qwen', 'embedding'), 'flux': ('black-forest-labs', 'FLUX'), 'ltx': ('Lightricks', 'LTX')}[family]
        return [('huggingface', 'https://huggingface.co/api/models?' + urlencode({'author': author, 'search': search, 'sort': 'createdAt', 'direction': -1, 'limit': 50}))]
    if family in {'gpt', 'gpt-image'}:
        return [('openai', 'https://developers.openai.com/api/docs/models/all'), ('deprecations', 'https://developers.openai.com/api/docs/deprecations')]
    if family == 'deepseek':
        return [('deepseek', 'https://api-docs.deepseek.com/updates/')]
    return []


def candidates(kind, body, item, url):
    family = item['family']
    found = []
    if kind == 'huggingface':
        data = json.loads(body)
        if not isinstance(data, list):
            raise ValueError('invalid model listing')
        owner = {'qwen': 'Qwen/', 'embedding': 'Qwen/', 'flux': 'black-forest-labs/', 'ltx': 'Lightricks/'}[family]
        for entry in data:
            model = entry.get('id', '') if isinstance(entry, dict) else ''
            if not isinstance(model, str) or not model.startswith(owner):
                continue
            if family == 'qwen' and any(s in model.lower() for s in ('embedding', 'reranker')):
                continue
            if family == 'embedding' and 'embedding' not in model.lower():
                continue
            if family == 'flux' and (entry.get('pipeline_tag') not in {None, 'text-to-image', 'image-to-image'}
                or any(word in model.lower() for word in ('action-', 'robot', '-video', '-audio'))):
                continue
            found.append(dict(candidate=model, source_url='https://huggingface.co/' + model, published_at=entry.get('createdAt'), evidence='官方模型仓库目录：' + model, kind='version'))
    else:
        text = visible_text(body)
        if len(text) < 100:
            raise ValueError('empty source')
        if kind == 'deprecations':
            for excerpt in retirement_rows(body, item['current_model']):
                found.append(dict(candidate=item['current_model'], source_url=url, published_at=None, evidence=excerpt[:1200], kind='retirement'))
            # Require the exact identifier and retirement words in the SAME
            # rendered paragraph/table row. Other models' notices cannot match.
            for block in visible_text(body, skip_tables=True).splitlines():
                model = item['current_model']
                hit = re.search(r'(?<![\w.-])' + re.escape(model) + r'(?![\w.-])', block, re.I)
                if hit and re.search(r'\b(deprecat\w*|shut\w*|retir\w*)\b', block, re.I):
                    excerpt = block[max(0, hit.start()-200):hit.end()+600]
                    # Wording changes become a new notice: the administrator must
                    # be reminded if an existing retirement announcement changes.
                    found.append(dict(candidate=model, source_url=url, published_at=None, evidence=excerpt, kind='retirement'))
        else:
            pattern = {'openai': r'gpt-(?:image-)?\d+(?:\.\d+)*(?:-[a-z0-9]+)*', 'deepseek': r'DeepSeek[- ]V?\d+(?:\.\d+)*(?:-[A-Za-z0-9]+)*'}[kind]
            for match in re.finditer(pattern, text, re.I):
                model = match.group(0)
                line = text[text.rfind('\n', 0, match.start()) + 1:text.find('\n', match.end()) if '\n' in text[match.end():] else len(text)]
                if kind == 'openai' and re.search(r'\b(deprecated|shut down|retired)\b', line, re.I):
                    continue
                if family == 'gpt-image' and 'image' not in model.lower():
                    continue
                if family == 'gpt' and 'image' in model.lower():
                    continue
                excerpt = text[max(0, match.start()-100):match.end()+300]
                found.append(dict(candidate=model, source_url=url, published_at=None, evidence=excerpt, kind='version'))
            if not found:
                raise ValueError('source format unrecognized')
    return found


def inspect_models(settings, fetch=official_get):
    results, notices = [], []
    cache = {}
    timeout = max(1, min(settings.model_version_http_timeout_seconds, 12))
    for item in inventory(settings):
        observations, failures, sources = [], [], source_urls(item)
        for kind, url in sources:
            try:
                if url not in cache:
                    try:
                        cache[url] = fetch(url, timeout)
                    except Exception:
                        cache[url] = None
                if cache[url] is None:
                    raise ValueError('unavailable')
                observations.extend(candidates(kind, cache[url], item, url))
            except Exception:
                failures.append(url)
        current = version(item['current_model'], item['family'])
        selected = []
        for candidate in observations:
            if item['family'] == 'deepseek':
                variant = next((v for v in ('pro', 'flash') if v in item['current_model'].lower()), None)
                if variant and variant not in candidate['candidate'].lower() and candidate['kind'] != 'retirement':
                    continue
            target = version(candidate['candidate'], item['family'])
            if candidate['kind'] == 'retirement' or (current and target and target > current):
                selected.append(candidate)
            elif current is None and target:
                # Alias IDs have no trustworthy deployed revision. Show source
                # announcements, explicitly NOT a confirmed upgrade comparison.
                if 'flash' not in item['current_model'].lower() or 'flash' in candidate['candidate'].lower():
                    selected.append({**candidate, 'kind': 'announcement'})
        # Keep at most five newest related candidates; not arbitrary numerically
        # different quantizations/revisions of the same release family.
        selected.sort(key=lambda c: version(c['candidate'], item['family']) or (), reverse=True)
        unique = {}
        for candidate in selected:
            key = (candidate['candidate'].lower(), candidate['kind'])
            unique.setdefault(key, candidate)
        for candidate in list(unique.values())[:5]:
            notices.append({**candidate, 'model_key': item['key'], 'current_model': item['current_model']})
        state = 'unmapped' if not sources else 'failed' if failures else 'candidate_found' if selected else 'needs_confirmation' if not current else 'no_candidate'
        results.append({**item, 'status': state, 'source_urls': [u for _, u in sources], 'failed_sources': failures,
                        'note': '仅发现同系列版本候选；接入渠道、兼容性、显存、费用及许可均待人工确认。' if selected else
                        '未发现可判定的新版本，不等于已是最新；别名、权重修订及渠道可用性仍需人工确认。'})
    return results, notices


def ensure_state(db):
    state = db.get(ModelVersionState, 'global')
    if state is None:
        db.add(ModelVersionState(id='global', attempts=0))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
        state = db.get(ModelVersionState, 'global')
    return state


def claim(db, trigger, now=None):
    now = now or utcnow()
    state = ensure_state(db)
    if aware(state.lease_until) and aware(state.lease_until) > now:
        return None
    due, _ = schedule(now)
    slot = due.isoformat()
    if trigger == 'scheduled' and state.slot == slot:
        if (state.attempts or 0) >= 3:
            return None
        if state.last_finished and aware(state.last_finished) >= aware(state.last_started) and state.results and not any(r['status'] == 'failed' for r in state.results):
            return None
        if state.last_started and now - aware(state.last_started) < timedelta(hours=6):
            return None
    if trigger == 'manual' and state.last_started and now - aware(state.last_started) < timedelta(minutes=1):
        return None
    token = uuid4().hex
    previous_token = state.lease_token
    changed = db.execute(update(ModelVersionState).execution_options(synchronize_session=False).where(ModelVersionState.id == 'global',
        or_(ModelVersionState.lease_until.is_(None), ModelVersionState.lease_until <= now)).values(
        lease_until=now + timedelta(minutes=20), lease_token=token, last_started=now, slot=slot,
        attempts=(state.attempts or 0) + 1 if state.slot == slot else 1))
    if changed.rowcount != 1:
        db.rollback()
        return None
    previous_run = db.get(ModelVersionRun, previous_token) if previous_token else None
    if previous_run and previous_run.status == 'running':
        previous_run.status, previous_run.finished_at = 'interrupted', now
        previous_run.error = '检查进程中断或租约到期，未声明检查通过。'
    db.add(ModelVersionRun(id=token, trigger=trigger, status='running', started_at=now))
    db.commit()
    return token


def finish(db, token, results, notices, now=None, error=None):
    now = now or utcnow()
    # Fence expired/replaced workers: they must not overwrite a newer run.
    state = db.scalar(select(ModelVersionState).where(ModelVersionState.id == 'global').with_for_update().execution_options(populate_existing=True))
    if not state or state.lease_token != token or not state.lease_until or aware(state.lease_until) <= now:
        return
    run = db.get(ModelVersionRun, token)
    run.status = 'failed' if error else 'partial' if any(r['status'] == 'failed' for r in results) else 'completed'
    run.results, run.finished_at, run.error = results, now, error
    for item in notices:
        signature = [item['model_key'], item['current_model'], item['candidate'].lower(), item['kind'], item['source_url']]
        if item['kind'] == 'retirement':
            signature.append(item['evidence'])
        identity = sha256(json.dumps(signature, ensure_ascii=False).encode()).hexdigest()
        if not db.get(ModelVersionNotice, identity):
            db.add(ModelVersionNotice(id=identity, **item, detected_at=now))
    state.results, state.last_finished, state.lease_until = results, now, None
    db.commit()


def execute(token):
    try:
        results, notices = inspect_models(get_settings())
        with SessionLocal() as db:
            finish(db, token, results, notices)
    except Exception:
        log.exception('Model version check failed')
        with SessionLocal() as db:
            finish(db, token, [], [], error='检查未完成，请稍后重试；未改变任何模型配置。')


async def scheduler_loop():
    await asyncio.sleep(30)
    while True:
        try:
            if get_settings().model_version_checks_enabled:
                def tick():
                    with SessionLocal() as db:
                        return claim(db, 'scheduled')
                token = await asyncio.to_thread(tick)
                if token:
                    await asyncio.to_thread(execute, token)
        except Exception:
            log.exception('Model version scheduler tick failed')
        await asyncio.sleep(60)


def snapshot(db, user_id, now=None):
    now = now or utcnow()
    state = db.get(ModelVersionState, 'global')
    items = inventory(get_settings())
    current = {i['key']: i['current_model'] for i in items}
    preferences = {p.notice_id: p for p in db.scalars(select(ModelVersionPreference).where(ModelVersionPreference.user_id == user_id))}
    notices = []
    for n in db.scalars(select(ModelVersionNotice).order_by(ModelVersionNotice.detected_at.desc()).limit(500)):
        if current.get(n.model_key) != n.current_model:
            continue
        pref = preferences.get(n.id)
        action = pref.action if pref else 'unread'
        if action == 'snoozed' and aware(pref.snoozed_until) <= now:
            action = 'unread'
        notices.append(dict(id=n.id, model_key=n.model_key, current_model=n.current_model, candidate=n.candidate, kind=n.kind,
            source_url=n.source_url, evidence=n.evidence, published_at=n.published_at, detected_at=iso(n.detected_at),
            action=action, snoozed_until=iso(pref.snoozed_until) if pref else None))
    running = bool(state and state.lease_until and aware(state.lease_until) > now)
    _, next_due = schedule(now)
    latest = db.scalar(select(ModelVersionRun).order_by(ModelVersionRun.started_at.desc()).limit(1))
    # Do not display results for a configuration that changed since the check.
    results = [r for r in (state.results or []) if current.get(r['key']) == r['current_model']] if state else []
    return dict(enabled=get_settings().model_version_checks_enabled, running=running, schedule='每月 1 日、15 日 09:00（北京时间）',
        next_check_at=iso(next_due), last_check_at=iso(state.last_finished) if state else None,
        last_status='interrupted' if latest and latest.status == 'running' and not running else latest.status if latest else 'never',
        last_error=latest.error if latest else None, inventory=items, results=results, notices=notices,
        unread_count=sum(n['action'] == 'unread' for n in notices), automatic_upgrade=False)
