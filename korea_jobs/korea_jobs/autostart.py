"""Автозапуск на Windows через Планировщик заданий.

    .venv\\Scripts\\python -m korea_jobs.autostart            включить
    .venv\\Scripts\\python -m korea_jobs.autostart --status   проверить
    .venv\\Scripts\\python -m korea_jobs.autostart --remove   выключить

Создаются два задания для текущего пользователя (права администратора не нужны):
- korea_jobs_parser: парсер раз в every_hours часов (settings.ini, [schedule]);
- korea_jobs_bot: каждые 5 минут проверяет, что бот запущен, и запускает его, если нет.
  Так бот сам поднимается после входа в Windows, сна или сбоя.
Оба работают через pythonw.exe, без чёрного окна; журналы пишутся в папку logs.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

from .config import load_settings

PARSER_TASK = "korea_jobs_parser"
BOT_TASK = "korea_jobs_bot"

TEMPLATE = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{description}</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <Repetition>
        <Interval>{interval}</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>{start}</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>{time_limit}</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{command}</Command>
      <Arguments>{arguments}</Arguments>
      <WorkingDirectory>{workdir}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def task_xml(*, description: str, interval: str, time_limit: str, command: str, arguments: str,
             workdir: str, start: datetime) -> str:
    return TEMPLATE.format(description=escape(description), interval=interval, time_limit=time_limit,
                           command=escape(command), arguments=escape(arguments), workdir=escape(workdir),
                           start=start.strftime("%Y-%m-%dT%H:%M:%S"))


def tasks(workdir: Path, pythonw: Path, settings: dict[str, str], now: datetime | None = None) -> dict[str, str]:
    """{имя задания: XML}."""
    now = (now or datetime.now()).replace(microsecond=0)
    hours = max(1, int(float(settings["every_hours"])))
    pages = max(1, int(float(settings["pages"])))
    return {
        PARSER_TASK: task_xml(
            description=f"korea_jobs: парсер вакансий, раз в {hours} ч ({workdir})",
            interval=f"PT{hours}H", time_limit="PT3H", command=str(pythonw),
            arguments=f"-m korea_jobs --pages {pages} --log logs\\parser.log",
            workdir=str(workdir), start=now + timedelta(minutes=2)),
        BOT_TASK: task_xml(
            description=f"korea_jobs: Telegram-бот, перезапуск при остановке ({workdir})",
            interval="PT5M", time_limit="PT0S", command=str(pythonw),
            arguments="-m korea_jobs.bot --log logs\\bot.log",
            workdir=str(workdir), start=now + timedelta(minutes=1)),
    }


def _schtasks(*args: str) -> tuple[int, str]:
    proc = subprocess.run(["schtasks", *args], capture_output=True)
    encoding = "oem" if sys.platform == "win32" else "utf-8"
    out = (proc.stdout + proc.stderr).decode(encoding, errors="replace").strip()
    return proc.returncode, out


def install(workdir: Path, settings: dict[str, str]) -> int:
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.is_file():
        print(f"Не нашёл {pythonw}. Запускайте так: .venv\\Scripts\\python -m korea_jobs.autostart")
        return 1
    if not settings["bot_token"]:
        print("Внимание: токен бота в settings.ini не задан, бот не запустится, пока его не впишете.")
    (workdir / "logs").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for name, xml in tasks(workdir, pythonw, settings).items():
            path = Path(tmp) / f"{name}.xml"
            path.write_text(xml, encoding="utf-16")
            code, out = _schtasks("/Create", "/TN", name, "/XML", str(path), "/F")
            if code:
                print(f"Не удалось создать задание {name}: {out}")
                return 1
            print(f"Задание {name} создано.")
    _schtasks("/Run", "/TN", BOT_TASK)
    hours = max(1, int(float(settings["every_hours"])))
    print(f"Готово. Парсер будет запускаться раз в {hours} ч (первый раз через 2 минуты), "
          f"бот запущен и будет перезапускаться сам.\n"
          f"Журналы: {workdir / 'logs'}\nПроверить: .venv\\Scripts\\python -m korea_jobs.autostart --status")
    return 0


def remove() -> int:
    for name in (PARSER_TASK, BOT_TASK):
        code, out = _schtasks("/Delete", "/TN", name, "/F")
        print(f"Задание {name} удалено." if code == 0 else f"{name}: {out}")
    print("Если бот ещё работает, остановите его в Диспетчере задач (процесс pythonw.exe) "
          "или просто перезагрузите компьютер.")
    return 0


def status() -> int:
    for name in (PARSER_TASK, BOT_TASK):
        code, out = _schtasks("/Query", "/TN", name, "/V", "/FO", "LIST")
        if code:
            print(f"{name}: не найдено")
            continue
        keep = ("Status", "Состояние", "Next Run", "Время следующего", "Last Run", "Время прошлого",
                "Last Result", "Последний результат")
        print(name)
        for line in out.splitlines():
            if line.strip().startswith(keep):
                print("    " + line.strip())
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="korea_jobs.autostart", description="Автозапуск парсера и бота в Windows")
    p.add_argument("--remove", action="store_true", help="выключить автозапуск")
    p.add_argument("--status", action="store_true", help="показать состояние заданий")
    p.add_argument("--config", default="settings.ini")
    args = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if sys.platform != "win32":
        print("Автозапуск через Планировщик заданий есть только в Windows.")
        return 1
    if args.remove:
        return remove()
    if args.status:
        return status()
    workdir = Path.cwd()
    if not (workdir / "korea_jobs" / "__init__.py").is_file():
        print("Запустите команду из папки korea_jobs (там, где лежат settings.ini и jobs.sqlite3).")
        return 1
    try:
        settings = load_settings(args.config)
    except ValueError as exc:
        print(exc)
        return 2
    return install(workdir, settings)


if __name__ == "__main__":
    sys.exit(main())
