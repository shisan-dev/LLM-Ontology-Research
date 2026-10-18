"""One export identity per property kind, domain and local name.

Unique names retain their legacy export IDs. Colliding names are qualified;
intermediate-model inverse_of remains a local name in the forward range class.
"""
from collections import Counter


def model_identity_errors(im):
    """Check structural identities without guessing semantic equivalence."""
    errors = []
    for name, count in Counter(c.id for c in im.classes).items():
        if count > 1:
            errors.append(f'类身份重复：{name}。')
    for kind, properties in [('对象', im.object_properties), ('数据', im.data_properties)]:
        for (domain, name), count in Counter((p.domain, p.id) for p in properties).items():
            if count > 1:
                errors.append(f'{kind}属性身份重复：{domain}.{name}。')
    return errors


def export_property_ids(im):
    errors = model_identity_errors(im)
    if errors:
        raise ValueError(' '.join(errors) + ' 必须解决重复身份，不能静默覆盖。')
    entries = [('object', p.domain, p.id) for p in im.object_properties]
    entries += [('data', p.domain, p.id) for p in im.data_properties]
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
