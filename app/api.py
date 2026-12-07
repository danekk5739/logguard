"""HTTP API и веб-панель на FastAPI.

Хранилище создаётся фабрикой repo_factory на каждый запрос (своё соединение с базой) - в тестах
подставляется фабрика, которая возвращает InMemoryRepository. Ключ журналов передаётся параметром.
"""
import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import __version__, journal, reports, service
from .domain import ACTIONS, ROLE_NAMES, VERDICTS

HERE = Path(__file__).resolve().parent
EXAMPLE_DATA = '{"param": "pressure", "value": 4.2, "unit": "бар"}'


class EntryIn(BaseModel):
    actor: str | None = None
    action: str | None = None
    data: dict | str | None = None
    ts: str | None = None


class FileIn(BaseModel):
    device: str | None = None
    content: str = ""


class VerifyIn(BaseModel):
    devices: list[str] | None = None


class Switch(BaseModel):
    active: bool


PARAM_RU = {"pressure": "давление", "flow": "расход", "temp": "температура", "cpu": "загрузка ЦП",
            "freq": "частота", "current": "ток", "setpoint": "уставка", "max_temp": "предел температуры",
            "ramp_time": "время разгона"}


def human(data):
    """Данные записи для людей: «давление = 4.2 бар», «код 401: аварийный останов»; иначе - JSON."""
    if not isinstance(data, dict):
        return json.dumps(data, ensure_ascii=False)
    if set(data) <= {"param", "value", "unit"} and "param" in data:
        name = PARAM_RU.get(data["param"], data["param"])
        return f"{name} = {data.get('value', '')} {data.get('unit', '')}".strip()
    if set(data) == {"code", "message"}:
        return f"код {data['code']}: {data['message']}"
    return json.dumps(data, ensure_ascii=False)


def problem_json(p):
    return {"seq": p.index, "kind": p.kind, "message": p.message}


def check_json(c):
    return {"device": c.code, "name": c.name, "entries": c.entries, "verdict": c.verdict, "head_seq": c.head_seq,
            "problems": [problem_json(p) for p in c.problems]}


def create_app(repo_factory, key, tz_name="Europe/Kaliningrad", now=None, skew_minutes=5):
    tz = ZoneInfo(tz_name)
    clock = now or (lambda: datetime.now(timezone.utc))
    skew = timedelta(minutes=skew_minutes)
    app = FastAPI(title="LogGuard: контроль целостности журналов оборудования", version=__version__)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    env = templates.env
    env.filters["local"] = lambda ts: reports.local(ts, tz).strftime("%d.%m.%Y %H:%M:%S")
    env.filters["ts"] = lambda s: s.replace("T", " ") if s else ""
    env.filters["action_ru"] = lambda a: ACTIONS.get(a, a)
    env.filters["role_ru"] = lambda r: ROLE_NAMES.get(r, r)
    env.filters["verdict_ru"] = lambda v: VERDICTS.get(v, "не проверялся") if v else "не проверялся"
    env.filters["kind_ru"] = lambda k: journal.KINDS.get(k, k)
    env.filters["category_ru"] = lambda c: reports.CATEGORIES.get(c, c)
    env.filters["data"] = lambda d: json.dumps(d, ensure_ascii=False)
    env.filters["human"] = human

    def local_now():
        return service.local_now(tz_name, clock)

    @contextmanager
    def repo():
        r = repo_factory()
        try:
            yield r
        finally:
            close = getattr(getattr(r, "conn", None), "close", None)
            if close:
                close()

    def page(request, name, **ctx):
        return templates.TemplateResponse(request, name, {"active": name.split(".")[0], **ctx})

    def device_or_404(r, code):
        device = r.devices().get(code.upper())
        if device is None:
            raise HTTPException(status_code=404, detail="устройство не найдено")
        return device

    # ---------- API ----------

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return RedirectResponse("/static/favicon.svg")

    @app.get("/api/health")
    def health():
        with repo() as r:
            rows = r.summary()
        return {"status": "ok", "version": __version__, "devices": len(rows),
                "entries": sum(x["entries"] for x in rows)}

    @app.get("/api/devices")
    def api_devices():
        with repo() as r:
            return [{**row, "verdict": row["verdict"] or None} for row in r.summary()]

    @app.get("/api/journal/{code}")
    def api_journal(code: str, limit: int = 100):
        with repo() as r:
            device = device_or_404(r, code)
            entries = r.entries(device.code)
        return {"device": device.code, "total": len(entries), "entries": entries[-limit:] if limit > 0 else []}

    @app.post("/api/journal/{code}", status_code=201)
    def api_write(code: str, body: EntryIn):
        raw = {"device": code, **body.model_dump()}
        raw["ts"] = raw["ts"] or local_now().isoformat()
        with repo() as r:
            result = service.write_event(raw, r, key, local_now(), source="api", skew=skew)
        if result.status != 201:
            raise HTTPException(status_code=result.status, detail=result.errors)
        return result.entry

    @app.get("/api/journal/{code}/export")
    def api_export(code: str):
        with repo() as r:
            device = device_or_404(r, code)
            text, digest = service.export_journal(device.code, r)
        return Response(text, media_type="application/x-ndjson; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{device.code}.jsonl"',
                                 "X-Checksum-SHA256": digest})

    @app.post("/api/verify", status_code=201)
    def api_verify(body: VerifyIn | None = None):
        codes = {c.upper() for c in body.devices} if body and body.devices else None
        with repo() as r:
            unknown = sorted(codes - set(r.devices())) if codes else []
            if unknown:
                raise HTTPException(status_code=404, detail="нет устройств: " + ", ".join(unknown))
            ver_id, checks = service.verify_all(r, key, local_now(), clock, codes, skew)
        return {"id": ver_id, "broken": sum(c.verdict == "broken" for c in checks),
                "devices": [check_json(c) for c in checks]}

    @app.get("/api/verifications/{ver_id}")
    def api_verification(ver_id: int):
        with repo() as r:
            v = r.verification(ver_id)
        if v is None:
            raise HTTPException(status_code=404, detail="проверка не найдена")
        return {k: (x.replace(tzinfo=timezone.utc).isoformat() if isinstance(x, datetime) else x)
                for k, x in v.items()}

    @app.post("/api/verify-file")
    def api_verify_file(body: FileIn):
        with repo() as r:
            users = {u.login: u.role for u in r.users().values()}
            roles = r.roles()
        count, problems = service.verify_file(body.content, body.device, key, local_now(), users, roles)
        return {"device": (body.device or "").upper(), "entries": count, "intact": not problems,
                "problems": [problem_json(p) for p in problems]}

    @app.get("/api/access")
    def api_access():
        with repo() as r:
            roles = r.roles()
            users = r.users()
        return {"roles": {k: sorted(v) for k, v in roles.items()},
                "users": [{"login": u.login, "full_name": u.full_name, "role": u.role, "active": u.active}
                          for u in users.values()]}

    @app.patch("/api/users/{login}")
    def api_user_switch(login: str, body: Switch):
        with repo() as r:
            if not r.set_user_active(login.lower(), body.active):
                raise HTTPException(status_code=404, detail="сотрудник не найден")
        return {"login": login.lower(), "active": body.active}

    # ---------- веб-панель ----------

    @app.get("/")
    def dashboard(request: Request):
        with repo() as r:
            rows = r.summary()
            vers = r.verifications(5)
            rejected = r.rejected(500)
            users = r.users()
        return page(request, "index.html", rows=rows, vers=vers, rejected=reports.rejected_totals(rejected),
                    rejected_count=len(rejected), entries=sum(x["entries"] for x in rows),
                    broken=[x for x in rows if x["verdict"] == "broken"],
                    users_active=sum(u.active for u in users.values()), users_total=len(users))

    def journal_page(request, code, form=None, errors=None, written=None):
        with repo() as r:
            device = device_or_404(r, code)
            entries = r.entries(device.code)
            users = [u for u in r.users().values() if u.active]
            last = next((x for x in r.summary() if x["code"] == device.code), {})
            ver = r.verification(last["verification_id"]) if last.get("verification_id") else None
            devices = sorted(r.devices())
        marks = {}
        for p in (ver["problems_list"] if ver else []):
            if p["code"] == device.code:
                marks.setdefault(p["seq"], []).append(p["message"])
        form = form or {"actor": users[0].login if users else "", "action": "event", "data": EXAMPLE_DATA,
                        "ts": local_now().isoformat()}
        present = {e["seq"] for e in entries}
        missing = {seq: msgs for seq, msgs in sorted(marks.items()) if seq not in present}
        return page(request, "journal.html", device=device, entries=list(reversed(entries))[:200],
                    total=len(entries), users=sorted(users, key=lambda u: u.login), form=form, errors=errors,
                    written=written, marks=marks, missing=missing, last=last, ver=ver, devices=devices,
                    actions=ACTIONS)

    @app.get("/journal/{code}")
    def journal_view(request: Request, code: str, written: int | None = None):
        return journal_page(request, code, written=written)

    @app.post("/journal/{code}/add")
    def journal_add(request: Request, code: str, actor: str = Form(""), action: str = Form(""), data: str = Form(""),
                    ts: str = Form("")):
        form = {"actor": actor, "action": action, "data": data, "ts": ts}
        with repo() as r:
            device = device_or_404(r, code)
            result = service.write_event({"device": device.code, **form}, r, key, local_now(), source="web", skew=skew)
        if result.status != 201:
            return journal_page(request, device.code, form=form, errors=result.errors)
        return RedirectResponse(f"/journal/{device.code}?written={result.entry['seq']}", status_code=303)

    @app.get("/journal/{code}/export")
    def journal_export(code: str):
        return api_export(code)

    @app.get("/verify")
    def verify_page(request: Request):
        with repo() as r:
            vers = r.verifications(50)
            devices = r.devices()
        return page(request, "verify.html", vers=vers, devices=sorted(devices.values(), key=lambda d: d.code))

    @app.post("/verify")
    async def verify_start(request: Request):
        form = await request.form()
        codes = set(form.getlist("device")) or None
        with repo() as r:
            ver_id, _ = service.verify_all(r, key, local_now(), clock, codes, skew)
        return RedirectResponse(f"/verifications/{ver_id}", status_code=303)

    @app.get("/verifications/{ver_id}")
    def verification_page(request: Request, ver_id: int, code: str | None = None):
        with repo() as r:
            v = r.verification(ver_id)
        if v is None:
            raise HTTPException(status_code=404, detail="проверка не найдена")
        problems = [p for p in v["problems_list"] if not code or p["code"] == code]
        return page(request, "verification.html", v=v, problems=problems, code=code or "")

    @app.get("/verify-file")
    def verify_file_form(request: Request):
        with repo() as r:
            devices = sorted(r.devices())
        first = devices[0] if devices else ""
        return page(request, "verify_file.html", devices=devices, result=None, form={"device": first})

    @app.post("/verify-file")
    async def verify_file_submit(request: Request, device: str = Form(""), upload: UploadFile = File(None)):
        content = (await upload.read()).decode("utf-8-sig", errors="replace") if upload else ""
        with repo() as r:
            devices = sorted(r.devices())
            users = {u.login: u.role for u in r.users().values()}
            roles = r.roles()
        if not content.strip():
            result = {"error": "выберите файл журнала (.jsonl)"}
        else:
            count, problems = service.verify_file(content, device, key, local_now(), users, roles)
            result = {"entries": count, "problems": problems, "name": upload.filename if upload else ""}
        return page(request, "verify_file.html", devices=devices, result=result, form={"device": device})

    @app.get("/access")
    def access_page(request: Request):
        with repo() as r:
            roles = r.roles()
            users = r.users()
        return page(request, "access.html", roles=roles, users=sorted(users.values(), key=lambda u: (u.role, u.login)),
                    actions=ACTIONS)

    @app.post("/access/{login}/toggle")
    def access_toggle(login: str):
        with repo() as r:
            user = r.users().get(login)
            if user is None:
                raise HTTPException(status_code=404, detail="сотрудник не найден")
            r.set_user_active(login, not user.active)
        return RedirectResponse("/access", status_code=303)

    @app.get("/report")
    def report_page(request: Request, date_from: str | None = None, date_to: str | None = None):
        today = local_now().date()
        date_from = date_from or (today - timedelta(days=7)).isoformat()
        date_to = date_to or today.isoformat()
        with repo() as r:
            rows = r.activity(date_from, date_to)
        totals = {a: sum(x[a] or 0 for x in rows) for a in (*ACTIONS, "total")}
        return page(request, "report.html", rows=rows, totals=totals, date_from=date_from, date_to=date_to)

    @app.get("/rejected")
    def rejected_page(request: Request, category: str | None = None):
        with repo() as r:
            rows = r.rejected(500)
        shown = [x for x in rows if not category or x["category"] == category]
        return page(request, "rejected.html", rows=shown[:200], totals=reports.rejected_totals(rows),
                    category=category or "", categories=reports.CATEGORIES)

    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        if request.url.path.startswith("/api/") or request.url.path.startswith("/docs"):
            return JSONResponse({"detail": getattr(exc, "detail", "не найдено")}, status_code=404)
        return templates.TemplateResponse(request, "error.html", {"active": "", "message": getattr(
            exc, "detail", "Страница не найдена")}, status_code=404)

    return app
