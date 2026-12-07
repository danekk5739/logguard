"""HTTP API и страницы веб-панели на хранилище в памяти (без запуска сервера)."""
from fastapi.testclient import TestClient

from app import journal
from app.api import create_app
from tests.conftest import KEY, NOW_UTC


def client_for(repo):
    return TestClient(create_app(lambda: repo, KEY, now=lambda: NOW_UTC))


def body(**kw):
    b = {"actor": "ivanov.a", "action": "event", "data": {"param": "pressure", "value": 4.2},
         "ts": "2026-12-06T11:00:00"}
    b.update(kw)
    return b


def test_health(repo):
    assert client_for(repo).get("/api/health").json() == {"status": "ok", "version": "1.1.0", "devices": 6,
                                                          "entries": 0}


def test_write_and_read_journal(repo):
    c = client_for(repo)
    r = c.post("/api/journal/p-101", json=body())
    assert r.status_code == 201 and r.json()["seq"] == 0 and len(r.json()["hash"]) == 64
    c.post("/api/journal/P-101", json=body(ts="2026-12-06T11:01:00", data='{"param": "flow", "value": 80}'))
    j = c.get("/api/journal/P-101?limit=1").json()
    assert j["total"] == 2 and j["entries"][0]["data"] == {"param": "flow", "value": 80}


def test_time_defaults_to_now(repo):
    r = client_for(repo).post("/api/journal/P-101", json=body(ts=None))
    assert r.json()["ts"] == "2026-12-06T12:00:00"


def test_write_errors_have_http_codes(repo):
    c = client_for(repo)
    c.post("/api/journal/P-101", json=body())
    assert c.post("/api/journal/P-101", json=body(action="config")).status_code == 403
    assert c.post("/api/journal/P-101", json=body(actor="nobody")).status_code == 403
    assert c.post("/api/journal/P-999", json=body()).status_code == 404
    assert c.post("/api/journal/P-101", json=body(ts="2026-12-06T10:00:00")).status_code == 409
    r = c.post("/api/journal/P-101", json=body(ts="завтра", data="[1]"))
    assert r.status_code == 422 and len(r.json()["detail"]) == 2
    assert c.post("/api/journal/P-101", json={"actor": 5, "data": 7}).status_code == 422   # отвергает pydantic
    assert len(repo.rejected()) == 5


def test_export_has_checksum_header(full):
    r = client_for(full).get("/api/journal/B-301/export")
    import hashlib
    assert r.headers["x-checksum-sha256"] == hashlib.sha256(r.content).hexdigest()
    assert 'filename="B-301.jsonl"' in r.headers["content-disposition"]
    assert journal.verify(journal.loads(r.text), journal.device_key(KEY, "B-301")) == []


def test_verify_api(full):
    c = client_for(full)
    r = c.post("/api/verify")
    assert r.status_code == 201 and r.json()["broken"] == 0 and len(r.json()["devices"]) == 6
    full.journals["P-102"][2]["data"] = {"value": 0}
    r = c.post("/api/verify", json={"devices": ["p-102"]})
    assert r.json()["devices"][0]["problems"] == [{"seq": 2, "kind": "hash",
                                                   "message": "контрольная сумма не совпала: запись изменена"}]
    assert c.post("/api/verify", json={"devices": ["NOPE"]}).status_code == 404
    v = c.get("/api/verifications/2").json()
    assert v["broken"] == 1 and v["started_at"].endswith("+00:00")
    assert c.get("/api/verifications/99").status_code == 404


def test_verify_file_api(full):
    c = client_for(full)
    text = c.get("/api/journal/C-201/export").text
    assert c.post("/api/verify-file", json={"device": "C-201", "content": text}).json()["intact"] is True
    r = c.post("/api/verify-file", json={"device": "C-201", "content": text.replace('"seq": 1,', '"seq": 7,')})
    assert r.json()["intact"] is False


def test_access_api(repo):
    c = client_for(repo)
    a = c.get("/api/access").json()
    assert a["roles"] == {"operator": ["alarm", "event"], "engineer": ["alarm", "config", "event"], "auditor": []}
    assert c.patch("/api/users/IVANOV.A", json={"active": False}).json() == {"login": "ivanov.a", "active": False}
    assert c.post("/api/journal/P-101", json=body()).status_code == 403
    assert c.patch("/api/users/nobody", json={"active": True}).status_code == 404


def test_pages_render(full):
    c = client_for(full)
    c.post("/verify")
    for path in ("/", "/journal/P-101", "/verify", "/verifications/1", "/verifications/1?code=P-101", "/verify-file",
                 "/access", "/report", "/report?date_from=2026-12-01&date_to=2026-12-01", "/rejected",
                 "/rejected?category=rights", "/api/devices", "/docs"):
        assert c.get(path).status_code == 200, path
    assert "Журнал цел" in c.get("/").text or "журналы целы" in c.get("/").text


def test_unknown_page_and_device(repo):
    c = client_for(repo)
    r = c.get("/journal/NOPE")
    assert r.status_code == 404 and "устройство не найдено" in r.text
    assert c.get("/api/journal/NOPE").json() == {"detail": "устройство не найдено"}
    assert c.get("/verifications/5").status_code == 404


def test_web_form_add_entry(repo):
    c = client_for(repo)
    r = c.post("/journal/P-101/add", data={"actor": "petrov.s", "action": "config", "ts": "2026-12-06T11:00:00",
                                           "data": '{"setpoint": 5.5}'}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/journal/P-101?written=0"
    assert "Запись №0 добавлена" in c.get(r.headers["location"]).text
    r = c.post("/journal/P-101/add", data={"actor": "ivanov.a", "action": "config", "ts": "2026-12-06T11:05:00",
                                           "data": '{"setpoint": 9}'})
    assert r.status_code == 200 and "не может записывать" in r.text and "9}" in r.text


def test_web_verify_marks_broken_entries(full):
    c = client_for(full)
    c.post("/verify")
    full.journals["PLC-01"][4]["actor"] = "smirnova.e" if full.journals["PLC-01"][4]["actor"] != "smirnova.e" \
        else "ivanov.a"
    r = c.post("/verify", data={"device": ["PLC-01", "P-101"]}, follow_redirects=False)
    assert r.headers["location"] == "/verifications/2"
    page = c.get("/verifications/2").text
    assert "нарушена целостность" in page and "контрольная сумма не совпала" in page
    jp = c.get("/journal/PLC-01").text
    assert "badrow" in jp and "целостность журнала нарушена" in jp
    assert "Нарушена целостность" in c.get("/").text or "нарушена" in c.get("/").text


def test_web_verify_file_upload(full):
    c = client_for(full)
    text = c.get("/api/journal/VFD-11/export").content
    r = c.post("/verify-file", data={"device": "VFD-11"}, files={"upload": ("VFD-11.jsonl", text)})
    assert "Журнал цел" in r.text
    r = c.post("/verify-file", data={"device": "P-101"}, files={"upload": ("VFD-11.jsonl", text)})
    assert "Целостность нарушена" in r.text
    r = c.post("/verify-file", data={"device": "P-101"}, files={"upload": ("empty.jsonl", b"")})
    assert "выберите файл" in r.text


def test_web_access_toggle(repo):
    c = client_for(repo)
    c.post("/access/orlova.m/toggle")
    assert repo.users()["orlova.m"].active is False
    assert c.post("/access/nobody/toggle").status_code == 404


def test_report_counts_by_action(full):
    rows = {r["code"]: r for r in full.activity("2026-12-01", "2026-12-02")}
    page = client_for(full).get("/report?date_from=2026-12-01&date_to=2026-12-02").text
    total = sum(r["total"] for r in rows.values())
    assert total == sum(len(full.entries(c)) for c in rows) and f"<td class=\"num\">{total}</td>" in page


def test_human_readable_data():
    from app.api import human
    assert human({"param": "pressure", "value": 4.2, "unit": "бар"}) == "давление = 4.2 бар"
    assert human({"param": "setpoint", "value": 5}) == "уставка = 5"
    assert human({"code": 401, "message": "аварийный останов"}) == "код 401: аварийный останов"
    assert human({"x": 1}) == '{"x": 1}' and human([1]) == "[1]"
