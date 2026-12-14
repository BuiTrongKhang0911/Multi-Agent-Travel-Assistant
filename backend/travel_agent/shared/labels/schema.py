"""Lossless conversion between the portable catalogue and MongoDB's three collections."""
from copy import deepcopy
from uuid import uuid5, NAMESPACE_URL
from .catalogue import snapshot_definitions
from travel_agent.planning.kb.poi_facts import valid_rooms


def room_ids(poi):
    return [c['room']['room_id'] for c in valid_rooms(poi)]


def base_definitions():
    return (item for item in snapshot_definitions() if item['origin'] == 'base')


def split_catalogue(rows, definitions, assignments):
    pois, tags = [], []
    labels = {x['_id']: x for x in base_definitions()}
    rooms = {}
    for raw in rows:
        poi = deepcopy(raw)
        pois.append(poi)
        pid, role = str(poi['_id']), poi['planning_role']

        def extract(container, field, scope, rid=None):
            metadata = container.pop('dish_tag_metadata', {}) if scope == 'onsite_dish' else {}
            for pos, value in enumerate(container.pop(field, [])):
                if scope == 'onsite_dish':
                    value = {'tag': value, **metadata.get(value, {})}
                key = value['tag']
                label_role = 'food' if scope == 'onsite_dish' else role
                lid = f'base:{label_role}:{key}'
                labels.setdefault(lid, {'_id': lid, 'key': key, 'role': label_role, 'origin': 'base'})
                tags.append({'_id': f'{pid}:{scope}:{rid}:{pos}', 'label_id': lid,
                             'poi_id': pid, 'origin': 'base', 'role': role,
                             'scope': scope, 'room_id': rid, 'position': pos, **value})

        extract(poi, 'labels', 'poi')
        if 'dining' in poi:
            extract(poi['dining'], 'dish_tags', 'dish')
        if poi.get('onsite_dining') is not None:
            extract(poi['onsite_dining'], 'dish_tags', 'onsite_dish')
        for index, cost in enumerate(poi.get('costs', [])):
            if cost['type'] == 'room':
                room = cost['room']
                rid = room.setdefault('room_id', uuid5(NAMESPACE_URL, f'{pid}/room/{index}').hex)
                extract(room, 'labels', 'room', rid)
        ids = [c['room']['room_id'] for c in poi.get('costs', []) if c['type'] == 'room']
        if len(ids) != len(set(ids)) or not all(ids):
            raise ValueError(f'Invalid room IDs: {pid}')
        rooms[pid] = room_ids(poi)
    for info in definitions:
        labels[info['_id']] = {'origin': 'runtime', **info}
    for row in assignments:
        pid = row['poi_id']
        if (pid not in rooms or row['tag'] not in labels
                or any(type(i) is not int or not 0 <= i < len(rooms[pid]) for i in row['rooms'])):
            raise ValueError(f'Orphan assignment: {row["_id"]}')
        tags.append({**row, 'origin': 'runtime', 'label_id': row['tag'],
                     'rooms': [rooms[pid][i] for i in row['rooms']]})
    return {'pois': pois, 'labels': list(labels.values()), 'tags': tags}


def attach_base(records, assignments):
    """Materialize labels only for this page, preserving original order and evidence."""
    by_id = {row['poi']['_id']: row['poi'] for row in records}
    if not by_id:
        return records
    rows = assignments.find({'origin':'base','poi_id':{'$in':list(by_id)}})
    return attach_rows(records, by_id, rows)


def attach_rows(records, by_id, rows):
    for p in by_id.values():
        if p.get('onsite_dining') is not None:
            p['onsite_dining'].setdefault('dish_tags', [])
        if p.get('dining') is not None:
            p['dining'].setdefault('dish_tags', [])
    fields = {'_id','label_id','origin','role','poi_id','scope','position','room_id'}
    for item in sorted(rows, key=lambda a: a['position']):
        p = by_id[item['poi_id']]
        target, field = p, 'labels'
        if item['scope'] == 'room':
            if 'costs' not in p:
                continue
            target = next(c['room'] for c in p['costs']
                          if (c.get('room') or {}).get('room_id') == item['room_id'])
        elif item['scope'] == 'onsite_dish':
            if 'onsite_dining' in p:
                p['onsite_dining']['dish_tags'].append(item['tag'])
            continue
        elif item['scope'] == 'dish':
            if 'dining' not in p:
                continue
            target, field = p['dining'], 'dish_tags'
        target.setdefault(field, []).append({k:v for k,v in item.items() if k not in fields})
    return records
