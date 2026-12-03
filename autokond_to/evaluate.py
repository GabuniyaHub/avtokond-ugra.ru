"""python -m autokond_to.evaluate labels.json predictions.json; ключи — ID исходников."""
import json
import sys


def distance(a, b):
    row = list(range(len(b)+1))
    for i, ca in enumerate(a, 1):
        new = [i]
        for j, cb in enumerate(b, 1):
            new.append(min(new[-1]+1, row[j]+1, row[j-1]+(ca != cb)))
        row = new
    return row[-1]


def evaluate(reference, predicted):
    tp = fp = fn = edits = characters = 0
    fields = {}
    for identity, expected in reference.items():
        actual = predicted.get(identity, {})
        for name in set(expected) | set(actual):
            a, b = str(expected.get(name, '')).strip(), str(actual.get(name, '')).strip()
            if a:
                stats = fields.setdefault(name, {'correct': 0, 'total': 0})
                stats['total'] += 1
                stats['correct'] += int(a == b)
                characters += len(a)
                edits += distance(a, b)
            tp += int(bool(a) and a == b)
            fp += int(bool(b) and a != b)
            fn += int(bool(a) and a != b)
    # Лишние документы в прогнозе также дают ложноположительные значения.
    fp += sum(bool(str(v).strip()) for key, values in predicted.items() if key not in reference for v in values.values())
    precision = tp/(tp+fp) if tp+fp else 0
    recall = tp/(tp+fn) if tp+fn else 0
    return {'CER': edits/characters if characters else None, 'precision': precision, 'recall': recall,
            'F1': 2*precision*recall/(precision+recall) if precision+recall else 0,
            'fields': {k: {**v, 'accuracy': v['correct']/v['total']} for k, v in fields.items()}}


if __name__ == '__main__':
    with open(sys.argv[1]) as a, open(sys.argv[2]) as b:
        print(json.dumps(evaluate(json.load(a), json.load(b)), ensure_ascii=False, indent=2))
