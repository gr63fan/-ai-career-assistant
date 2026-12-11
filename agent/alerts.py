"""Parse job-alert text exported by a trusted mail connector. Never follow tracking links."""
import re
from urllib.parse import urlsplit
from html import unescape

LINK = re.compile(r'\[([^\]]+)\]\((https://[^\s)]+)\)')
ROLES = [
 ("Management Consulting", r'\b(?:consultant|consulting|консультант|консалтинг)\b'),
 ("Strategy & Operations", r'\b(?:strategy|strategic|operations|стратег\w*|операцион\w*)\b'),
 ("Business Development & Partnerships", r'\b(?:business development|partnerships?|развити\w* бизнеса|партнер\w*|партнёр\w*)\b'),
 ("Product Management", r'\b(?:product manager|product owner|продукт\w* менеджер|менеджер\w* по продукт\w*|менеджер\w* продукта|продакт\w*)\b'),
 ("Project Management", r'\b(?:project manager|program manager|pmo|менеджер\w* проектов|менеджер\w* проекта|проджект\w*)\b'),
]
def extract(subject, body):
    if not re.search(r'подходящие вакансии|вакансии по подписке|new jobs similar|jobs you may be interested|job alert', subject, re.I):
        return []
    found = {}
    for match in LINK.finditer(body):
        label, raw = match.groups()
        try:
            u = urlsplit(unescape(raw))
            if u.username or u.password or u.port not in (None,443):
                continue
        except ValueError:
            continue
        host = u.hostname or ''
        if host in ('hh.ru','www.hh.ru','spb.hh.ru'):
            m = re.fullmatch(r'/vacancy/(\d+)/?',u.path)
            source, prefix = 'hh', 'https://hh.ru/vacancy/'
        elif host in ('linkedin.com','www.linkedin.com'):
            m = re.fullmatch(r'/(?:comm/)?jobs/view/(\d+)/?',u.path)
            source, prefix = 'linkedin','https://www.linkedin.com/jobs/view/'
        else:
            continue
        if not m or label.casefold().strip() in ('посмотреть вакансию','view job','apply'):
            continue
        jid = m.group(1)
        title = label.splitlines()[0].strip()
        key = (source,jid)
        # LinkedIn digest often links the logo before the actual job title.
        if source == 'linkedin' and '\n' not in label:
            continue
        roles = [name for name,pattern in ROLES if re.search(pattern,title,re.I)]
        found[key] = dict(source=source,id=jid,url=prefix+jid,title=title,
                          role_candidates=roles,status='needs_verification' if roles else 'unclassified',
                          active=None,published_at=None,hard_requirements='unknown')
    return list(found.values())
