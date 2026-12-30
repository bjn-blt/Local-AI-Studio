"""Small, bounded input shapes for the two experimental model tasks."""


def decision_question(payload):
    mode=payload.get('decision_type','choice')
    question={'type':mode,'instructions':payload['question']}
    options=[line.strip() for line in payload.get('options','').splitlines() if line.strip()]
    if mode not in ('choice','score','noul'):raise ValueError('Unsupported decision type')
    if mode=='noul':
        if options:raise ValueError('Leave options empty for a yes/no decision')
    else:
        if not 2<=len(options)<=12:raise ValueError('Enter 2–12 options or scale levels, one per line')
        if any(len(option)>120 for option in options):raise ValueError('Keep each option or scale level within 120 characters')
        if len(set(option.casefold() for option in options))!=len(options):raise ValueError('Use distinct options or scale levels')
        question['criteria']={option:option for option in options} if mode=='choice' else options
    return {'decision':question}
