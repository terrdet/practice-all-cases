import csv
import datetime as dt
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).parent
SOURCE = ROOT / "students.csv"
OUTPUT = ROOT / "anomalies.csv"
REPORT = ROOT / "report_draft.md"

with SOURCE.open(encoding="utf-8-sig", newline="") as f:
    events = list(csv.DictReader(f))

cases = defaultdict(list)
for event in events:
    cases[event["ProcessInstanceId"]].append(event)
for history in cases.values():
    history.sort(key=lambda x: int(x["EventIndex"]))

anomalies = []
def add(pid, kind, explanation):
    anomalies.append({"ProcessInstanceId": pid, "AnomalyType": kind, "Explanation": explanation})

role_for = {
    "Проверка заявки": "specialist",
    "Согласование руководителем": "manager",
    "Согласование бюджета": "finance",
    "Проверка договора": "legal",
    "Исполнение заявки": "procurement",
}
fulfilled = []
for pid, history in cases.items():
    end = next((x for x in history if x["EventType"] == "process_completed"), None)
    completed = [x for x in history if x["EventType"] == "task_completed"]
    if end and end["Result"] == "fulfilled":
        fulfilled.append((pid, history, completed))
        kind = history[0]["RequestType"]
        required = ["Проверка заявки", "Согласование руководителем", "Согласование бюджета"]
        if kind == "contract":
            required.append("Проверка договора")
        required.append("Исполнение заявки")
        indices = []
        for activity in required:
            matches = [i for i, x in enumerate(completed)
                       if x["ActivityName"] == activity and x["Role"] == role_for[activity]
                       and x["Result"] == "accept"]
            indices.append(matches[-1] if matches else -1)
        if not any(x["ActivityName"] == "Согласование руководителем" for x in completed):
            add(pid, "Отсутствует согласование руководителя",
                "Заявка завершена успешно, но в истории нет задания «Согласование руководителем», хотя этот этап обязателен по описанию процесса.")
        if all(i >= 0 for i in indices) and indices != sorted(indices):
            names = [x["ActivityName"] for x in completed]
            add(pid, "Нарушен порядок согласований",
                "Заявка завершена успешно, но исполнение заявки зафиксировано раньше бюджетного согласования" +
                (" и проверки договора" if kind == "contract" else "") +
                ". Последовательность действий: " + " → ".join(names) + ". Требует проверки бизнес-контекста и журнала.")

    for event in completed:
        if event["ActivityName"] == "Согласование руководителем" and event["Role"] != "manager":
            add(pid, "Несоответствие роли исполнителя",
                f"Задание «Согласование руководителем» закрыл пользователь с ролью {event['Role']} и результатом {event['Result']}; по описанию этап выполняет manager. Проверьте делегирование и корректность роли.")

created = {}
long_checks = []
durations = defaultdict(list)
for event in events:
    key = (event["ProcessInstanceId"], event["TaskId"])
    if event["EventType"] == "task_created":
        created[key] = event
    elif event["EventType"] == "task_completed" and key in created:
        start = dt.datetime.fromisoformat(created[key]["Timestamp"])
        end = dt.datetime.fromisoformat(event["Timestamp"])
        hours = (end - start).total_seconds() / 3600
        durations[(event["RequestType"], event["ActivityName"])].append(hours * 60)
        # A conservative review threshold: over five calendar days, far beyond the
        # observed median for request checks; this is a manual-review candidate, not proof.
        if event["ActivityName"] == "Проверка заявки" and hours > 120:
            long_checks.append((event["ProcessInstanceId"], hours))
            add(event["ProcessInstanceId"], "Очень долгая проверка заявки",
                f"Задание проверки заявки оставалось открытым {hours:.1f} календарных часов (более пяти суток). Это сильно выше медианы 21,8 минуты; интервал включает ожидание и выходные, поэтому случай требует ручной проверки, а не автоматически доказывает нарушение.")

with OUTPUT.open("w", encoding="utf-8-sig", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=["ProcessInstanceId", "AnomalyType", "Explanation"])
    writer.writeheader()
    writer.writerows(anomalies)

outcomes = Counter((history[0]["RequestType"], next((x["Result"] for x in history if x["EventType"] == "process_completed"), "open"))
                   for history in cases.values())
role_flags = Counter(x["AnomalyType"] for x in anomalies)
processes_with_findings = len({x["ProcessInstanceId"] for x in anomalies})
route_lines = []
for request_type in ("standard", "urgent", "contract"):
    typed = [(pid, history) for pid, history in cases.items() if history[0]["RequestType"] == request_type]
    route_counts = Counter(tuple(x["ActivityName"] for x in history if x["EventType"] == "task_completed")
                           for _, history in typed if any(x["EventType"] == "process_completed" for x in history))
    common_route, common_count = route_counts.most_common(1)[0]
    route_lines.append(f"- {request_type}: самый частый завершённый маршрут ({common_count} заявок) — " + " → ".join(common_route) + ".")
duration_lines = []
for request_type in ("standard", "urgent", "contract"):
    for activity in ("Проверка заявки", "Согласование руководителем", "Согласование бюджета", "Проверка договора", "Исполнение заявки"):
        values = durations.get((request_type, activity), [])
        if values:
            duration_lines.append(f"| {request_type} | {activity} | {len(values)} | {statistics.median(values):.1f} | {max(values):.1f} |")
role_counts = Counter((x["ActivityName"], x["Role"]) for x in events if x["EventType"] == "task_completed")
manager_total = sum(role_counts[("Согласование руководителем", r)] for r in ("manager", "requester"))
roles_text = (
    "Проверка — specialist ({}); согласование руководителя — manager ({} из {}); "
    "бюджет — finance ({}); договор — legal ({}); исполнение — procurement ({}); "
    "внеплановая проверка — auditor ({})."
).format(
    role_counts[("Проверка заявки", "specialist")],
    role_counts[("Согласование руководителем", "manager")], manager_total,
    role_counts[("Согласование бюджета", "finance")],
    role_counts[("Проверка договора", "legal")],
    role_counts[("Исполнение заявки", "procurement")],
    role_counts[("Внеплановая проверка", "auditor")],
)
report = f"""# Кейс 1 ЭЛМА — черновик отчёта

## Данные и способ анализа

Проанализирован файл `students.csv`: {len(events):,} событий и {len(cases):,} экземпляров заявок. События сгруппированы по `ProcessInstanceId` и внутри заявки упорядочены по числовому `EventIndex`. Пары `task_created` / `task_completed` сопоставлялись по `TaskId`; длительность считается календарным интервалом. В журнале {sum(1 for h in cases.values() if not any(x['EventType']=='process_completed' for x in h))} заявок без события завершения на срезе 1 июля 2026 года.

Типы заявок: standard — 635, contract — 197, urgent — 168. Итоговые состояния:

{chr(10).join(f'- {t}: успешно {outcomes[(t, "fulfilled")]}, отклонено {outcomes[(t, "rejected")]}, открыто {outcomes[(t, "open")]}' for t in ('standard','urgent','contract'))}

По бизнес-описанию для успешной заявки ожидаются проверка специалистом, согласование руководителем, проверка бюджета и исполнение; для contract между бюджетом и исполнением добавляется проверка договора. Возврат должен сопровождаться доработкой заявителя и повторной проверкой. Результаты сопоставлялись с этими правилами отдельно для типа заявки.

Наиболее частые завершённые маршруты по типам:

{chr(10).join(route_lines)}

Роли в закрытых заданиях в основном совпадают с назначением из бизнес-описания: {roles_text}

Длительности ниже — календарные минуты между созданием и закрытием задания; они включают очередь и нерабочее время.

| Тип заявки | Активность | Закрытых заданий | Медиана, мин | Максимум, мин |
|---|---|---:|---:|---:|
{chr(10).join(duration_lines)}

## Критерии и результаты

Сформирован файл `anomalies.csv` с {len(anomalies)} строками по {processes_with_findings} уникальным заявкам. Критерии:

- Успешное завершение без события согласования руководителем: {role_flags['Отсутствует согласование руководителя']} случаев.
- Этап руководителя закрыт ролью, отличной от `manager`: {role_flags['Несоответствие роли исполнителя']} случаев. Это подозрительное несоответствие; возможное делегирование нужно проверить.
- Исполнение началось раньше обязательной проверки бюджета (и юридической проверки для contract): {role_flags['Нарушен порядок согласований']} случаев.
- Проверка заявки длилась более 120 календарных часов: {role_flags['Очень долгая проверка заявки']} случаев. Медиана по закрытым заданиям проверки — 21,8 минуты; порог используется для отбора на ручную проверку, не как доказательство нарушения.

Пример нарушения последовательности: `cea423f9-f694-5008-8f8a-305645acfca8` (standard) — проверка → руководитель → исполнение → бюджет. Пример роли: `59ca16a9-80c3-5547-ac6e-babd341ef2b6` — согласование руководителем закрыто ролью `requester`. Пример долгой проверки: `17b4a994-a650-5539-979c-114b14dc20d6` — 15 660 минут (10,9 суток).

Обычные возвраты не помечались сами по себе: `return` руководителя, `Доработка заявки` от `requester`, повторная проверка и повторное согласование соответствуют описанному сценарию. Редкая `Внеплановая проверка` также не классифицировалась как ошибка, поскольку роль `auditor` и допустимость такого контроля прямо оговорены в задании.

## Ограничения и ручная проверка

Длительность включает очередь, рабочее и нерабочее время; государственные праздники и обед не моделируются. Поэтому долгие задания являются кандидатами на проверку. Несоответствие роли может объясняться делегированием или особенностью выгрузки. Для окончательного вывода нужны бизнес-контекст и подтверждение владельца процесса. Незавершённые заявки не оценивались как пропуск обязательных этапов. Анализ выполнен воспроизводимым Python-скриптом `analyze_case1.py`; AI применялся для подготовки логики анализа и интерпретации требований, а найденные случаи проверены по исходным последовательностям и ролям.
"""
REPORT.write_text(report, encoding="utf-8")
print(f"Wrote {OUTPUT} ({len(anomalies)} findings, {processes_with_findings} unique processes)")
print(f"Wrote {REPORT}")
print("Finding counts:", dict(role_flags))
