"""One export identity per property kind, domain and local name.

Unique names retain their legacy export IDs. Colliding names are qualified;
intermediate-model inverse_of remains a local name in the forward range class.
"""
from collections import Counter


def export_property_ids(im):
    entries = [('object', p.domain, p.id) for p in im.object_properties]
    entries += [('data', p.domain, p.id) for p in im.data_properties]
    if len(entries) != len(set(entries)):
        raise ValueError('重复的属性身份：必须先解决同类同名属性冲突，不能静默覆盖。')
    counts = Counter(key[2] for key in entries)
    reserved = {c.id for c in im.classes}
    result = {}
    # Reserve all unqualified names before generating qualified names.
    used = reserved | {k[2] for k in entries if counts[k[2]] == 1 and k[2] not in reserved}
    for key in sorted(entries):
        kind, domain, name = key
        if counts[name] == 1 and name not in reserved:
            result[key] = name
            continue
        candidate = f'{kind}.{domain}.{name}'
        while candidate in used:
            candidate = 'property.' + candidate
        used.add(candidate)
        result[key] = candidate
    return result


def inverse_export_id(prop, ids):
    if not prop.inverse_of:
        return ''
    key = ('object', prop.range, prop.inverse_of)
    if key not in ids:
        raise ValueError(f'{prop.domain}.{prop.id} 的逆属性身份无法解析：{key}')
    return ids[key]
