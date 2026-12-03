import json

cat = json.load(open('catalog/learning_catalog.json'))

print('=== MÓDULOS EN CATÁLOGO ===')
for m in cat['modules']:
    if m['id'].startswith('support'):
        print(f"  {m['id']}: course={m['course_id']}, level={m['level_id']}")

print()
print('=== EVALUACIONES EN CATÁLOGO ===')
for e in cat['evaluations']:
    if 'support-incident-analysis' in e['id'] or e['module_id'] == 'support-incident-analysis':
        print(f"  {e['id']}: module={e['module_id']}, type={e['type']}")

print()
print('=== PRODUCTION SUPPORT INTERMEDIO ===')
for c in cat['courses']:
    if c['id'] == 'production-support':
        inter = c['contents_by_level']['intermediate']
        print(f"  module_ids: {inter['module_ids']}")
        print(f"  prerequisites: {inter['prerequisites']}")
        print(f"  competency_ids: {inter['competency_ids']}")
        print(f"  availability: {inter['availability']}")

print()
print('=== INTERMEDIATE CONTENT FILE ===')
inter = json.load(open('catalog/intermediate_courses.json'))
print(f"  level_id: {inter['level_id']}")
print(f"  courses: {[c['id'] for c in inter['courses']]}")
for c in inter['courses']:
    for m in c['modules']:
        print(f"  module: {m['id']} - {m['title']}")
        print(f"    objective: {m['objective'][:80]}...")
        print(f"    concepts: {len(m.get('concepts', []))}")
        print(f"    explanation: {len(m.get('explanation', []))} items")
        print(f"    worked_example: {'worked_example' in m}")
        print(f"    guided_practice: {m.get('guided_practice', {}).get('id', 'N/A')}")
        print(f"    independent_practice: {m.get('independent_practice', {}).get('id', 'N/A')}")
        print(f"    verification: {'verification' in m}")
        print(f"    common_errors: {len(m.get('common_errors', []))}")
        print(f"    assessment: {m.get('assessment', {}).get('id', 'N/A')} ({len(m.get('assessment', {}).get('questions', []))} questions)")
        print(f"    review_topics: {len(m.get('assessment', {}).get('review_topics', {}))}")