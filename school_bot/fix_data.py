from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
TECH_CLASSES = ("8А", "8Б", "9А", "9Б")

total = 0
for path in sorted(DATA.glob("lessons_*.csv")):
    out_lines = []
    changed = 0
    text = path.read_text(encoding="utf-8")
    for line in text.splitlines():
        parts = line.split(",")
        if len(parts) == 8 and parts[0] != "day":
            teacher, subject, cls, groups = parts[2], parts[3], parts[4], parts[5]
            new_subject = subject
            if teacher == "Горощенко Т.Б.":
                new_subject = "Французский язык"
            elif subject == "Французская технология":
                new_subject = "Технология"
            elif (
                teacher == "Фоменко Е.В."
                and subject == "Физика"
                and groups == "т"
                and cls in TECH_CLASSES
            ):
                new_subject = "Технология"
            if new_subject != subject:
                parts[3] = new_subject
                changed += 1
            line = ",".join(parts)
        out_lines.append(line)
    path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print(f"{path.name}: изменено строк {changed}")
    total += changed

script = ROOT / "import_schedule.py"
code = script.read_text(encoding="utf-8")
if "Технология (подгруппа)" not in code:
    code = code.replace(
        '"фт": ("fr_tech", "Французская технология")',
        '"фт": ("fr_tech", "Технология (подгруппа)")',
    )
    script.write_text(code, encoding="utf-8")
    print("import_schedule.py: название группы обновлено")

print(f"Всего изменено строк в данных: {total}")
