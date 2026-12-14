"""Read the teaching kit verbatim. Each request gets its own SQLite copy and closed scope."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from graphlib import CycleError, TopologicalSorter

from .base import COURSE, HOME, Problem, parse, require, sha

DB = "dynamic_dispatching.db"
MANIFEST = parse((HOME / "course.sha256.json").read_bytes())
SCOPE = {
    "equipment_ids": ("dataset_equipment", "equipment_id"),
    "order_ids": ("orders", "order_id"),
    "task_ids": ("tasks", "task_id"),
}


def source(name):
    require(name in MANIFEST, "未知的课程文件。")
    try:
        raw = (COURSE / name).read_bytes()
    except OSError as exc:
        raise Problem(f"找不到第三题课程文件 {name}。请恢复原件。", 503) from exc
    require(sha(raw) == MANIFEST[name], f"第三题原件校验失败，请从原资料恢复 {name}。", 503)
    return raw


def clone():
    db = sqlite3.connect(":memory:")
    db.deserialize(source(DB))
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def validate_scope(db, dataset, scenario):
    require(
        isinstance(scenario, dict)
        and type(scenario.get("schema_version")) is int
        and scenario["schema_version"] == 1,
        "不支持该课程场景格式。",
    )
    require(
        dataset
        and dataset["dataset_id"] == scenario.get("dataset_id")
        and dataset["dataset_type"] == scenario.get("scenario_type")
        and type(scenario.get("simulation_time")) is int
        and dataset["simulation_time_min"] == scenario["simulation_time"],
        "场景与快照不符。",
    )
    scope = scenario.get("task_scope")
    require(isinstance(scope, dict) and set(scope) == SCOPE.keys(), "缺少完整任务范围。")
    for field, (table, col) in SCOPE.items():
        expected = {
            r[0]
            for r in db.execute(f"SELECT {col} FROM {table} WHERE dataset_id=?", (dataset["dataset_id"],))
        }
        ids = scope[field]
        require(
            isinstance(ids, list)
            and all(type(x) is str for x in ids)
            and len(ids) == len(expected) > 0
            and set(ids) == expected,
            f"场景的 {field} 与数据集闭集不一致。",
        )


def apply_changes(db, dataset, changes):
    """Allow precisely the two operations used in the eight supplied input files."""
    require(type(changes) is list, "场景变化必须为列表。")
    audit = []
    did = dataset["dataset_id"]
    try:
        with db:
            db.execute("BEGIN")
            for item in changes:
                require(
                    isinstance(item, dict) and set(item) == {"operation", "table", "key", "values"},
                    "状态变化字段不完整。",
                )
                operation, table = item["operation"], item["table"]
                key, values = item["key"], item["values"]
                require(
                    type(key) is dict and key.get("dataset_id") == did and type(values) is dict,
                    "事件不属于当前数据集。",
                )
                if (operation, table) == ("update", "equipment_events"):
                    require(
                        set(key) == {"dataset_id", "event_id"}
                        and type(key["event_id"]) is str
                        and set(values) == {"expected_recovery_min"}
                        and type(values["expected_recovery_min"]) is int,
                        "恢复预测字段不正确。",
                    )
                    cur = db.execute(
                        "UPDATE equipment_events SET expected_recovery_min=:expected_recovery_min "
                        "WHERE dataset_id=:dataset_id AND event_id=:event_id",
                        key | values,
                    )
                elif (operation, table) == ("insert", "equipment_busy_periods"):
                    require(
                        set(key) == {"dataset_id", "busy_id"}
                        and type(key["busy_id"]) is str
                        and set(values) == {"equipment_id", "start_min", "end_min", "busy_type", "reason"}
                        and all(type(values[k]) is int for k in ("start_min", "end_min"))
                        and all(type(values[k]) is str for k in ("equipment_id", "reason", "busy_type")),
                        "占用字段不正确。",
                    )
                    cur = db.execute(
                        "INSERT INTO equipment_busy_periods "
                        "(dataset_id,busy_id,equipment_id,start_min,end_min,busy_type,reason) "
                        "VALUES(:dataset_id,:busy_id,:equipment_id,:start_min,:end_min,:busy_type,:reason)",
                        key | values,
                    )
                else:
                    raise Problem("课程场景包含不支持的变更。")
                require(cur.rowcount == 1, "状态更新必须正好命中一行。")
                audit.append({**item, "matched": cur.rowcount})
            require(not db.execute("PRAGMA foreign_key_check").fetchall(), "场景数据外键错误。")
    except (sqlite3.Error, OverflowError) as exc:
        raise Problem("课程场景主键、时间或外键冲突，全部变更已撤销。") from exc
    return audit


def check_snapshot(s):
    tasks, machines, before = s["tasks"], s["machines"], s["before"]
    require(
        tasks
        and machines
        and tasks.keys() == before.keys()
        and {t["order"] for t in tasks.values()} == s["orders"].keys(),
        "原计划、订单或状态记录不完整。",
    )
    try:
        tuple(TopologicalSorter({i: t["after"] for i, t in tasks.items()}).static_order())
    except CycleError as exc:
        raise Problem("工序依赖成环 " + " → ".join(exc.args[1])) from exc
    tails = {}
    for i in sorted(before, key=lambda k: (before[k]["start"], k)):
        p, t = before[i], tasks[i]
        m, a, b = p["machine"], p["start"], p["end"]
        state = {"pending": a >= s["as_of"], "running": a <= s["as_of"] < b, "completed": b <= s["as_of"]}
        require(
            state.get(t["state"]) and t["protected"] == (t["state"] != "pending"),
            f"{i} 的执行状态与快照冲突。",
        )
        require(
            m in t["eligible"]
            and all(k in machines and t["method"] in machines[k]["skills"] for k in t["eligible"]),
            f"{i} 的设备资格有误。",
        )
        require(
            b - a == t["duration"] > 0
            and a >= max(s["start"], t["release"], machines[m]["available"])
            and a >= tails.get(m, 0)
            and all(k in before and before[k]["end"] <= a for k in t["after"]),
            f"{i} 的原计划存在时长、开工、依赖或资源冲突。",
        )
        tails[m] = b
    require(
        len(set(e["id"] for e in s["events"])) == len(s["events"])
        and all(e["target"] in machines and 0 <= e["start"] < e["end"] for e in s["events"]),
        "设备日历范围或事件编号有误。",
    )


def read_snapshot(db, ds, ref, scene, audit):
    did = ds["dataset_id"]

    def rows(sql):
        return db.execute(sql, (did,)).fetchall()

    machines = {
        r["equipment_id"]: dict(
            name=r["equipment_name"],
            type=r["equipment_type"],
            status=r["status"],
            available=r["available_from_min"],
            skills=[],
        )
        for r in rows(
            "SELECT * FROM dataset_equipment JOIN equipment USING(equipment_id) "
            "WHERE dataset_id=? ORDER BY equipment_id"
        )
    }
    for r in rows(
        "SELECT * FROM dataset_equipment JOIN equipment_capabilities USING(equipment_id) "
        "WHERE dataset_id=? ORDER BY method"
    ):
        machines[r["equipment_id"]]["skills"].append(r["method"])
    orders = {
        r["order_id"]: dict(
            name=r["order_name"], due=r["due_min"], priority=r["priority"], quantity=r["quantity"]
        )
        for r in rows("SELECT * FROM orders WHERE dataset_id=? ORDER BY order_id")
    }
    tasks = {}
    for r in rows(
        "SELECT * FROM tasks LEFT JOIN execution_status USING(dataset_id,task_id) "
        "WHERE dataset_id=? ORDER BY task_id"
    ):
        require(
            r["duration_basis"] == "batch" and r["as_of_min"] == ds["simulation_time_min"],
            "整批工时或执行快照不一致。",
        )
        tasks[r["task_id"]] = dict(
            order=r["order_id"],
            method=r["method"],
            duration=r["duration_min"],
            release=r["release_min"],
            state=r["status"],
            protected=bool(r["protected"]),
            after=[],
            eligible=[],
        )
    for r in rows("SELECT * FROM task_dependencies WHERE dataset_id=? ORDER BY predecessor_task_id"):
        tasks[r["successor_task_id"]]["after"].append(r["predecessor_task_id"])
    for r in rows("SELECT * FROM task_equipment_mapping WHERE dataset_id=? ORDER BY equipment_id"):
        tasks[r["task_id"]]["eligible"].append(r["equipment_id"])
    before = {
        r["task_id"]: dict(machine=r["equipment_id"], start=r["start_min"], end=r["end_min"])
        for r in rows("SELECT * FROM original_schedules WHERE dataset_id=? ORDER BY task_id")
    }
    changed = {c["key"].get("event_id", c["key"].get("busy_id")) for c in audit}
    events = []
    for table, key, kind, end, note in [
        ("equipment_events", "event_id", "fault", "expected_recovery_min", "description"),
        ("equipment_busy_periods", "busy_id", "busy", "end_min", "reason"),
    ]:
        for r in rows(f"SELECT * FROM {table} WHERE dataset_id=? ORDER BY {key}"):
            events.append(
                dict(
                    id=r[key],
                    kind=kind,
                    target=r["equipment_id"],
                    start=r["start_min"],
                    end=r[end],
                    origin="scenario" if r[key] in changed else "database",
                    note=r[note],
                )
            )
    s = dict(
        ref=ref,
        dataset=did,
        name=ds["dataset_name"],
        workshop=ds["workshop_id"],
        start=ds["production_start_min"],
        as_of=ds["simulation_time_min"],
        orders=orders,
        machines=machines,
        tasks=tasks,
        before=before,
        events=events,
        applied=audit,
        title=scene["scenario_name"] if scene else ds["dataset_name"],
        instruction=scene["user_instruction"] if scene else "",
        description=scene["description"] if scene else ds["description"],
        source={"path": DB, "sha256": MANIFEST[DB], "scenario_sha256": sha(scene) if scene else None},
    )
    check_snapshot(s)
    s["digest"] = sha(s)
    return s


def load(ref):
    require(type(ref) is str, "请选择快照或课程场景。")
    scene = None
    for file in MANIFEST:
        if file.startswith("scenarios/") and file.endswith(".json") and file.split("/")[-1] == ref + ".json":
            scene = parse(source(file))
            require(scene.get("scenario_id") == ref, "场景编号不符。")
            break
    with closing(clone()) as db:
        did = scene["dataset_id"] if scene else ref
        ds = db.execute("SELECT * FROM datasets WHERE dataset_id=?", (did,)).fetchone()
        require(ds, "未知的课程快照或场景。")
        audit = []
        if scene:
            validate_scope(db, ds, scene)
            audit = apply_changes(db, ds, scene["state_changes"])
        return read_snapshot(db, ds, ref, scene, audit)


def catalog():
    with closing(clone()) as db:
        ids = [r[0] for r in db.execute("SELECT dataset_id FROM datasets ORDER BY dataset_id")]
    ids.extend(
        sorted(
            (f.split("/")[-1][:-5] for f in MANIFEST if f.startswith("scenarios/") and f.endswith(".json")),
            key=lambda k: (not k.startswith("S"), k),
        )
    )
    result = []
    for ref in ids:
        s = load(ref)
        result.append(
            {
                k: s[k]
                for k in (
                    "ref",
                    "dataset",
                    "title",
                    "description",
                    "instruction",
                    "as_of",
                    "events",
                    "digest",
                )
            }
            | {"counts": {k: len(s[k]) for k in ("tasks", "orders", "machines")}}
        )
    return result


def verify_files():
    for file in MANIFEST:
        source(file)
    with closing(clone()) as db:
        require(
            db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            and not db.execute("PRAGMA foreign_key_check").fetchall(),
            "第三题课程库校验失败。",
        )
        tables = db.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    return dict(files=len(MANIFEST), tables=tables, snapshots=len(catalog()), sha256=sha(MANIFEST))
