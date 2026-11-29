import csv
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).parent
with (ROOT / "students.csv").open(encoding="utf-8-sig", newline="") as f:
    events = list(csv.DictReader(f))

cases = defaultdict(list)
for event in events:
    cases[event["ProcessInstanceId"]].append(event)
for history in cases.values():
    history.sort(key=lambda x: int(x["EventIndex"]))

routes = Counter()
route_examples = {}
activity_cases = Counter()
activity_events = Counter()
transitions = Counter()
outcomes = Counter()
for pid, history in cases.items():
    actions = [x for x in history if x["EventType"] == "task_completed"]
    start = next(x["ActivityName"] for x in history if x["EventType"] == "process_started")
    end = next(x for x in history if x["EventType"] == "process_completed")
    # Full route includes the business start and terminal activity as well as tasks.
    route = tuple([start] + [x["ActivityName"] for x in actions] + [end["ActivityName"]])
    routes[route] += 1
    route_examples.setdefault(route, pid)
    outcomes[end["Result"]] += 1
    sequence = [start] + [x["ActivityName"] for x in actions] + [end["ActivityName"]]
    transitions.update(zip(sequence, sequence[1:]))
    for name in {x["ActivityName"] for x in actions}:
        activity_cases[name] += 1
    for action in actions:
        activity_events[action["ActivityName"]] += 1

with (ROOT / "variants.csv").open("w", encoding="utf-8-sig", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["Variant", "Route", "NumberOfCases", "Share"])
    total = len(cases)
    for number, (route, count) in enumerate(routes.most_common(), start=1):
        writer.writerow([f"V{number:02d}", " > ".join(route), count, f"{count / total:.4f}"])

with (ROOT / "student_transitions.csv").open("w", encoding="utf-8-sig", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["SourceActivity", "TargetActivity"])
    for source, target in sorted(transitions):
        writer.writerow([source, target])

activities = sorted(activity_events, key=lambda x: (-activity_events[x], x))
activity_table = "\n".join(f"| {name} | {activity_events[name]} | {activity_cases[name]} |" for name in activities)
route_lines = []
for i, (route, count) in enumerate(routes.most_common(), start=1):
    route_lines.append(f"| V{i:02d} | {' → '.join(route)} | {count} | {count / len(cases):.1%} | `{route_examples[route]}` |")

diagram = """```mermaid
flowchart TD
    S([Начало]) --> R[Регистрация заявки]
    R --> P[Первичная проверка]
    P -->|reject| X[Заявка отклонена]
    P -->|accept| M[Согласование руководителем]
    M -->|reject| X
    M -->|cancel| C[Заявка отменена]
    M -->|return: 174 случая| D[Доработка заявки]
    D --> P
    M -->|accept| B[Проверка бюджета]
    B -->|обычный наблюдаемый вариант| E[Исполнение закупки]
    B -->|дополнительное согласование| A[Дополнительное согласование]
    A --> E
    E --> F[Заявка выполнена]
    X --> Z([Конец])
    C --> Z
    F --> Z
```"""

report = f"""# Кейс 2 ЭЛМА — восстановление процесса

## Данные и метод

В файле `students.csv` {len(events):,} событий для {len(cases):,} экземпляров. Все истории имеют начало и терминальное событие; незавершённых историй нет. События группировались по `ProcessInstanceId` и сортировались по числовому `EventIndex`. Для маршрута использованы реальные имена активностей: начальное `Регистрация заявки`, все `task_completed` в исходном порядке и терминальная активность (`Заявка выполнена`, `Заявка отклонена` или `Заявка отменена`). Так повторные действия сохраняются, а границы экземпляра не теряются. В CSV переходов включены только непосредственно соседние наблюдаемые активности; вымышленных шлюзов в нём нет.

Итоги: {outcomes['fulfilled']} заявки завершены успешно, {outcomes['rejected']} отклонены, {outcomes['cancelled']} отменены. Наблюдается {len(routes)} полных вариантов; они покрывают все экземпляры.

## Активности и частоты

| Активность | Число событий | Число заявок |
|---|---:|---:|
{activity_table}

Начало каждой истории — `Регистрация заявки` ({len(cases)} случаев). Финальная активность соответствует результату: `Заявка выполнена` — {outcomes['fulfilled']}, `Заявка отклонена` — {outcomes['rejected']}, `Заявка отменена` — {outcomes['cancelled']}.

## Варианты маршрута

| Вариант | Полная последовательность | Заявок | Доля | Пример ProcessInstanceId |
|---|---|---:|---:|---|
{chr(10).join(route_lines)}

Основной маршрут — V01, {routes.most_common(1)[0][1]} заявок ({routes.most_common(1)[0][1]/len(cases):.1%}): регистрация → первичная проверка → согласование руководителем → бюджет → исполнение → успешное завершение. Необязательное `Дополнительное согласование` встречается в {activity_cases['Дополнительное согласование']} заявках. Возврат через `Доработка заявки` наблюдается в {activity_cases['Доработка заявки']} заявках; активности проверки и руководителя после возврата повторяются. Случай с двумя возвратами отражён в отдельном варианте.

Первичная проверка иногда завершает историю отказом ({sum(1 for h in cases.values() if any(x['ActivityName']=='Первичная проверка' and x['Result']=='reject' for x in h))} заявок). На этапе руководителя наблюдаются принятие, возврат, отказ и отмена: соответственно 911, 174, 18 и 26 событий. Эти исходы не смешивались в одну общую альтернативу. Редкие варианты сохранены в таблице и не названы ошибками.

## Схема наблюдаемого поведения

Сплошные стрелки показывают переходы, присутствующие в историях. Подписи исходов отражают поле `Result`; схема представляет наблюдаемую модель, а не внутреннюю BPMN-конфигурацию системы.

{diagram}

## Ограничения

Журнал синтетический; выводы относятся только к этим 1 000 историям. Порядок событий показывает наблюдаемую последовательность, но не доказывает единственно возможную внутреннюю реализацию шлюзов. Интервалы между событиями могут включать ожидание и нерабочее время. Анализ выполнен воспроизводимым скриптом `analyze_case2.py`; подсчёты вариантов и переходов можно повторить из исходного CSV.
"""
(ROOT / "report_draft.md").write_text(report, encoding="utf-8")
print(f"Events={len(events)} processes={len(cases)} complete_variants={len(routes)} transitions={len(transitions)}")
print("Wrote variants.csv, student_transitions.csv, report_draft.md")
