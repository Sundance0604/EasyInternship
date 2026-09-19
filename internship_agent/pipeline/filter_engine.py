"""Known mismatches reject locally; unknown attributes proceed to AI."""
ALIASES = {'债券': '固收', '固定收益': '固收', 'ibd': '投行', '投资银行': '投行',
           '深圳市': '深圳', '北京市': '北京', '上海市': '上海'}


def normalized(values):
    return {ALIASES.get(v.strip().lower(), v.strip().lower()) for v in values if v.strip()}


def rejection_reasons(job, criteria):
    reasons = []
    if not criteria.start_time <= job.source_published_at <= criteria.end_time:
        reasons.append('发布时间不在筛选区间')
    for name, actual, allowed in [('城市', job.cities, criteria.cities), ('行业', job.industries, criteria.industries)]:
        if actual and allowed and normalized(actual).isdisjoint(normalized(allowed)):
            reasons.append(name + '不符合所选条件')
    if normalized(job.subfields) & normalized(criteria.exclude_subfields):
        reasons.append('命中排除子领域')
    # Include is a preference; empty means unrestricted. Unknown fields never hard-reject.
    return reasons
