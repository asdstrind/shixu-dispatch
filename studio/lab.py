"""Read-only execution studies. A branch is a replayable list of commands, never a client plan."""

from __future__ import annotations

import re

from . import VERSION, course, manual, manual_checks, shelf, simulation, solver, validator
from .agent import recheck
from .base import STRATEGIES, Problem, now, require, sha

ORIGINS = {"nominal": "异常前原计划", "disrupted": "受阻后原机等待", **STRATEGIES}
MAX_EDITS = 32


def _check_command(recipe):
    require(
        type(recipe) is dict
        and set(recipe)
        in (
            {"seed", "moves"},
            {"seed", "moves", "scenario"},
            {"seed", "moves", "scenario", "start_sha256"},
        )
        and type(recipe["seed"]) is str
        and recipe["seed"] in ORIGINS
        and type(recipe["moves"]) is list
        and len(recipe["moves"]) <= MAX_EDITS,
        "推演需要明确起点和操作记录，单个分支最多 32 步。",
    )
    for move in recipe["moves"]:
        require(type(move) is dict and type(move.get("at")) is int, "编辑操作缺少决策时刻。")
    if "scenario" in recipe:
        require(recipe["seed"] in STRATEGIES, "变更条件时须从重排结果新建分支。")
    if "start_sha256" in recipe:
        require(
            type(recipe["start_sha256"]) is str and re.fullmatch("[0-9a-f]{64}", recipe["start_sha256"]),
            "分支起点摘要无效。",
        )


def _solve(s, events, allow, blocked):
    """Re-run both course algorithms. Every outcome bears the original 11-check receipt."""
    valid, trials, variants = {}, [], {}
    for key in STRATEGIES:
        if key == "substitute" and not allow:
            continue
        ranked = []
        for item in solver.propose(s, events, key, blocked=blocked):
            row = validator.validate(s, events, item["plan"], key, allow, blocked=blocked)
            trials.append(dict(strategy=key, valid=row["valid"], plan_sha256=row["plan_sha256"]))
            if row["valid"]:
                validator.check_metadata(s, item)
                ranked.append((validator.score(row), sorted(item["moves"].items()), {**item, **row}))
        if ranked:
            ranked.sort(key=lambda entry: entry[:2])
            valid[key] = ranked[0][2]
            variants[key] = {row["plan_sha256"]: row for _, _, row in ranked}
    comparison = validator.compare(valid)
    report = dict(**comparison, trials=trials, metrics={k: v["metrics"] for k, v in valid.items()})
    return valid, report, variants


def _scenario(s, original, scenario):
    require(
        type(scenario) is dict
        and set(scenario) == {"recoveries", "allow", "blocked"}
        and type(scenario["recoveries"]) is dict,
        "请核对故障恢复时间和换机范围。",
    )
    allow, blocked = scenario["allow"], scenario["blocked"]
    validator.check_policy(s, allow, blocked)
    ends = scenario["recoveries"]
    faults = {e["id"]: e for e in original if e["kind"] == "fault"}
    require(ends.keys() <= faults.keys(), "只能改变当前故障的预计恢复时间，不能移动固定占用。")
    for key, end in ends.items():
        start = faults[key]["start"]
        require(
            type(end) is int and start < end <= min(start + 43200, 44640),
            "恢复时刻须在故障之后，持续不超过 30 天。",
        )
    events = [
        dict(e, end=ends[e["id"]], origin="simulation", note="沙盘设定的恢复时刻。")
        if e["id"] in ends and ends[e["id"]] != e["end"]
        else dict(e)
        for e in original
    ]
    validator.check_events(s, events)
    return events, allow, blocked


def _diff(before, after):
    return {k: dict(before=row, after=after[k]) for k, row in before.items() if after[k] != row}


def _basis(verified, slot):
    """A receipt for one independently reviewed edit, including its immediate economic impact."""
    return dict(
        move=slot,
        checks=verified["checks"],
        steps=verified["steps"],
        plan_sha256=verified["plan_sha256"],
        metrics=verified["metrics"],
    )


class Lab:
    def __init__(self, jobs, ref, run=None):
        self.jobs = jobs
        self.s = s = course.load(ref)
        self.run = run
        self.result = None
        self.source = {}
        if run is not None:
            require(type(run) is str and re.fullmatch("[a-f0-9]{32}", run), "调度记录编号无效。")
            record = jobs.get(run)
            require(record["ref"] == ref and record["status"] == "done", "调度版本与当前场景不匹配。")
            result = record.get("result") or {}
            recheck(result)
            self.result = result
            self.source = {k: c for k, c in result["candidates"].items() if c["valid"]}
        intent = self.result["intent"] if self.result else {}
        self.events, self.allow = intent.get("events", s["events"]), intent.get("allow", True)
        self.blocked = intent.get("blocked", {})
        self.recommended = self.result["recommended"] if self.result else None
        self.hypothetical = bool(intent.get("hypothetical"))
        validator.check_events(s, self.events)
        validator.check_policy(s, self.allow, self.blocked)
        self.key = sha(
            [
                s["digest"],
                run,
                self.events,
                self.allow,
                self.blocked,
                self.recommended,
                {k: v["plan_sha256"] for k, v in self.source.items()},
            ]
        )
        self.cache = {}
        self.solutions = {}

    def context(self):
        return dict(
            version=VERSION,
            ref=self.s["ref"],
            run=self.run,
            key=self.key,
            snapshot=self.s["digest"],
            events=self.events,
            allow=self.allow,
            blocked=self.blocked,
            recommended=self.recommended,
            hypothetical=self.hypothetical,
            max_edits=MAX_EDITS,
            checks={**validator.CHECKS, **manual_checks.CHECKS},
        )

    def _study(self, scenario):
        digest = sha(scenario)
        if digest not in self.solutions:
            conditions = _scenario(self.s, self.events, scenario)
            self.solutions[digest] = (*conditions, *_solve(self.s, *conditions))
        return self.solutions[digest]

    def solve(self, scenario):
        # Keep the regular D07 comparison and existing receipts byte-for-byte stable.
        return self._study(scenario)[:5]

    def base(self, recipe):
        seed, s = recipe["seed"], self.s
        scenario = recipe.get("scenario")
        events, allow, blocked = self.events, self.allow, self.blocked
        origin, comparison, reasons, checks = "simulation", None, {}, []
        if "scenario" in recipe:
            events, allow, blocked, options, comparison, variants = self._study(scenario)
            require(seed in options, "当前条件下没有这种策略的有效方案。")
            c = options[seed]
            if "start_sha256" in recipe:
                # This is a selector, never a client-supplied plan or validation result.
                # Recreate it under the current verified snapshot, calendar and policy.
                c = variants[seed].get(recipe["start_sha256"])
                require(c, "无法在当前策略、日历与换机限制下复现指定的已验证起点。")
                comparison = dict(
                    comparison,
                    variant=dict(
                        strategy=seed,
                        plan_sha256=c["plan_sha256"],
                        metrics=c["metrics"],
                        default_sha256=options[seed]["plan_sha256"],
                    ),
                )
            origin = "scenario"
        elif seed in STRATEGIES:
            require(seed in self.source, "请先从同一轮已验证候选创建分支。")
            c = self.source[seed]
            origin = "hypothesis" if self.hypothetical else "record"
        else:
            require(
                seed != "nominal" or not recipe["moves"], "异常前原计划只读，请从受阻轨迹或调度方案开始调整。"
            )
            execution = simulation.simulate(s, events, s["before"], mode=seed)
            events = execution["events"]
            plan = execution["plan"]
            if seed == "disrupted":
                shift = self.source.get("right_shift")
                if shift:
                    require(plan == shift["plan"], "原机等待结果与已验证右移计划不同，已停止推演。")
                checks = list(validator.CHECKS)
            return plan, events, allow, blocked, origin, comparison, reasons, checks, execution
        return c["plan"], events, allow, blocked, origin, comparison, c["reasons"], c["checks"], None

    def evaluate(self, recipe):
        _check_command(recipe)
        digest = sha(recipe)
        if digest in self.cache:
            return self.cache[digest]
        s = self.s
        plan, events, allow, blocked, origin, comparison, reasons, checks, execution = self.base(recipe)
        start_plan, reasons = plan, dict(reasons)
        floor = s["as_of"]
        log = []
        for move in recipe["moves"]:
            require(
                move["at"] >= floor, "回看时不能倒改已推进的执行过程。请撤销到对应步骤，或从起点新建分支。"
            )
            trial = manual.edit(s, events, plan, move, allow=allow, blocked=blocked)
            require(trial["valid"], " ".join(v["message"] for v in trial["violations"]) or "调整未通过检查。")
            # A different solver seed may already satisfy a user's pin. Keep that
            # explicit constraint in the replay log even when its delta is empty.
            require(plan != trial["plan"] or origin == "scenario", "本次操作没有改变排程。")
            step = _basis(trial, move)
            step["delta"] = _diff(plan, trial["plan"])
            step["before_sha256"] = sha(plan)
            log.append(step)
            reasons.update(trial["steps"])
            floor = move["at"]
            plan, checks = trial["plan"], trial["checks"]
        if not execution or log:
            execution = simulation.simulate(s, events, plan)
        expected = validator.assessment(s, plan)
        require(
            execution["plan"] == plan
            and execution["metrics"] == expected["metrics"]
            and execution["orders"] == expected["orders"]
            and execution["calendar"] == sha(events),
            "执行轨迹与独立计划评价不符，已停止预览。",
        )
        audit = dict(
            version=VERSION,
            ref=s["ref"],
            source_run=self.run,
            source=self.key,
            snapshot=s["digest"],
            calendar=sha(events),
            policy=sha([allow, blocked]),
            start_plan=sha(start_plan),
            plan=sha(plan),
            checks=checks,
            operations=log,
            frames=sha(execution["frames"]),
            comparison=comparison,
            recipe=recipe,
        )
        seed = recipe["seed"]
        if origin in ("record", "hypothesis"):
            audit.update(validation=self.source[seed]["validation"], verified=self.result["verified"])
        track = dict(
            **execution,
            recipe=recipe,
            checks=checks,
            log=log,
            reasons=reasons,
            delta=_diff(start_plan, plan),
            origin=origin,
            manual=bool(log),
            allow=allow,
            blocked=blocked,
            comparison=comparison,
            changes=expected["changes"],
            floor=floor,
            audit=audit,
            receipt=sha(audit),
            impact=solver.impact(s, events),
        )
        self.cache[digest] = track
        return track

    def open(self):
        tracks = {
            seed: self.evaluate(dict(seed=seed, moves=[])) for seed in ("nominal", "disrupted", *self.source)
        }
        return dict(context=self.context(), tracks=tracks, branches=saved(self.jobs, self.key))

    def preview(self, track, move):
        require(track["recipe"]["seed"] != "nominal", "异常前计划只读。")
        require(len(track["log"]) < MAX_EDITS, "分支已达 32 步，请回退或从起点新建。")
        require(
            type(move) is dict
            and set(move) == {"task", "machine", "start", "at"}
            and type(move["at"]) is int
            and move["at"] >= track["floor"],
            "请核对操作时刻。不能从已保留步骤之前调整后续任务。",
        )
        choices = {}
        for method in ("exact", "gap", "flow"):
            cmd = dict(move, method=method)
            row = manual.edit(
                self.s,
                track["events"],
                track["plan"],
                cmd,
                allow=track["allow"],
                blocked=track["blocked"],
            )
            item = dict(move=cmd, valid=row["valid"], violations=row["violations"])
            if row["valid"]:
                # A slot preview cannot be retained until full replay passes.
                item.update(
                    delta=_diff(track["plan"], row["plan"]),
                    plan_sha256=row["plan_sha256"],
                    orders=row["orders"],
                    metrics=row["metrics"],
                    checks=row["checks"],
                    steps=row["steps"],
                    slot=row["plan"][move["task"]],
                )
            choices[method] = item
        return dict(receipt=track["receipt"], choices=choices)

    def replan(self, scenario):
        _, _, _, proposals, decision = self.solve(scenario)
        tracks = {key: self.evaluate(dict(seed=key, scenario=scenario, moves=[])) for key in proposals}
        return dict(tracks=tracks, decision=decision)

    def compact(self, track, at, *, companion=None):
        """Try left shifts within the verified queues. No job passes another or its nominal start.

        Processing the current sequence by start time is a topological traversal:
        all durations are positive, so both resource and routing parents precede it.
        Each new slot is first checked as a single-gap edit, then replayed as an
        explicit time selection. Only accepting these exact pins changes a branch.
        """
        check_at(self.s, track, at, companion)
        require(track["recipe"]["seed"] != "nominal", "原计划只读，请先切换到受阻等待或调度方案。")
        original = track["recipe"]["moves"]
        require(at >= track["floor"] or not original, "回看时不能调整，请跳回最后一次决定之后。")
        pinned = {row["task"] for row in original}
        protected = set(pinned)
        earliest = max(self.s["as_of"], at)
        past = at > self.s["as_of"]
        old = track["plan"]
        current = old
        moves = []
        last = {}
        for i in sorted(old, key=lambda task: (old[task]["start"], task)):
            p = old[i]
            m = p["machine"]
            if self.s["tasks"][i]["protected"] or (past and p["start"] <= at):
                protected.add(i)
            limit = max(earliest + int(past), self.s["before"][i]["start"], last.get(m, 0))
            if i not in protected and limit < p["start"]:
                move = dict(task=i, machine=m, start=limit, at=earliest, method="gap")
                row = manual.edit(
                    self.s, track["events"], current, move, allow=track["allow"], blocked=track["blocked"]
                )
                require(row["valid"], "检查空档时发现约束不满足，未采用任何时段。")
                target = row["plan"][i]
                require(target["start"] <= p["start"], "空档复算会推迟原时段。")
                if target["start"] < p["start"]:
                    moves.append(dict(move, start=target["start"], method="exact"))
                    current = row["plan"]
            last[m] = current[i]["end"]
        require(len(moves) + len(original) <= MAX_EDITS, "剩余编辑步数不足，请在较早的分支上检查空档。")
        final = self.evaluate(dict(track["recipe"], moves=original + moves))
        require(
            final["plan"] == current and all(current[i] == old[i] for i in protected),
            "试排时段或锁定条件复核不符。",
        )
        require(
            all(final["orders"][j]["end"] <= v["end"] for j, v in track["orders"].items()),
            "空档调整不能推迟其他订单。",
        )

        def rank(t):
            return tuple(t["metrics"][k] for k in validator.PRIORITY)

        if moves:
            require(rank(final) < rank(track), "调整未改善 D07 目标，保持原计划。")
        return dict(
            better=bool(moves),
            recipe=final["recipe"],
            receipt=final["receipt"],
            metrics=final["metrics"],
            delta=_diff(old, current),
            pinned=sorted(pinned),
            explicit=moves,
            at=at,
        )

    def alternative(self, track, at, *, companion=None):
        """Compare solver seeds, replaying all commands with identical user-set time slots.

        Protect the observed past, including every operation already started. Report
        exclusions; the operator can separately restart a hypothetical at the snapshot.
        """
        check_at(self.s, track, at, companion)
        require(track["recipe"]["seed"] != "nominal", "异常前计划只读，请先观察受阻后的执行过程。")
        scenario = track["recipe"].get("scenario") or dict(
            recoveries={}, allow=track["allow"], blocked=track["blocked"]
        )
        _, _, _, seeds, report, variants = self._study(scenario)
        moves = track["recipe"]["moves"]
        require(at >= track["floor"] or not moves, "请回到最近操作时刻以后，再保留人工条件重排。")
        pinned = {m["task"] for m in moves}
        observed = track["plan"]

        def replay(seed, signature):
            recipe = dict(seed=seed, moves=moves, scenario=scenario)
            if signature != seeds[seed]["plan_sha256"]:
                recipe["start_sha256"] = signature
            other = self.evaluate(recipe)
            require(
                all(other["plan"][i] == observed[i] for i in pinned),
                "人工指定任务的最终设备或时刻会变化。",
            )
            for i, p in observed.items():
                trial = other["plan"][i]
                started = at > self.s["as_of"] and min(p["start"], trial["start"]) <= at
                if started or self.s["tasks"][i]["protected"]:
                    require(p == trial, f"{i} 会改变当前时刻之前的执行结果。")
            return other

        def rank(t):
            return tuple(t["metrics"][key] for key in validator.PRIORITY)

        # A strategy's initial winner can become infeasible or inferior after pinning.
        # Only reduce each strategy to its best candidate AFTER replay and execution.
        excluded, eligible, attempts = {}, [], []
        for seed, group in variants.items():
            accepted, failures = [], []
            for signature in group:
                trial = dict(strategy=seed, start_sha256=signature)
                try:
                    other = replay(seed, signature)
                except Problem as exc:
                    failures.append(str(exc))
                    trial.update(eligible=False, reason=str(exc))
                else:
                    accepted.append(other)
                    trial.update(eligible=True, plan_sha256=other["plan_sha256"], metrics=other["metrics"])
                attempts.append(trial)
            if accepted:
                eligible.append(min(accepted, key=rank))
            else:
                excluded[seed] = " ".join(dict.fromkeys(failures))
        chosen = min([track, *eligible], key=rank)
        return dict(
            compared=[
                dict(seed=t["recipe"]["seed"], metrics=t["metrics"], receipt=t["receipt"]) for t in eligible
            ],
            excluded=excluded,
            pinned=sorted(pinned),
            at=at,
            generated=len(report["trials"]),
            **({"attempts": attempts} if len(attempts) > len(variants) else {}),
            better=chosen["receipt"] != track["receipt"],
            recipe=chosen["recipe"],
            metrics=chosen["metrics"],
            delta=_diff(observed, chosen["plan"]),
            receipt=chosen["receipt"],
            criterion=next(
                (k for k in validator.PRIORITY if chosen["metrics"][k] != track["metrics"][k]), None
            ),
        )


def check_at(s, track, at, companion=None):
    # After the shorter plan finishes, its final state can still be inspected
    # on a paired clock. The upper bound comes from two verified timelines.
    end = max(track["end"], companion["end"]) if companion else track["end"]
    require(type(at) is int and s["start"] <= at <= end, "时刻超出当前轨迹。")


def saved(jobs, source=None):
    return shelf.scan(jobs.history.root, lambda key: jobs.get(key), source)


def save(lab, track, name):
    return shelf.save(lab, track, name)


def handle(jobs, path, body, *, cancel=None):
    fields = {
        "open": set(),
        "evaluate": {"recipe"},
        "preview": {"recipe", "receipt", "move"},
        "replan": {"scenario"},
        "alternative": {"recipe", "receipt", "at"},
        "save": {"recipe", "receipt", "name"},
        "review": {"recipe", "receipt"},
        "ask": {"recipe", "receipt", "query"},
        "station": {"recipe", "receipt", "machine", "at", "compare", "reference"},
    }
    require(path in fields, "未找到推演操作。", 404)
    required = fields[path] | {"ref", "run"}
    if path != "open":
        required.add("key")
    require(set(body) == required, "推演参数不正确，请重新打开。")
    lab = Lab(jobs, body["ref"], body["run"])
    if path == "open":
        return lab.open()
    require(body["key"] == lab.key, "调度条件或原始快照已更新，请重新打开。", 409)
    if path == "replan":
        return lab.replan(body["scenario"])
    track = lab.evaluate(body["recipe"])
    if path == "evaluate":
        return track
    require(track["receipt"] == body["receipt"], "与已核验分支不符，请重新加载源记录。", 409)
    if path == "preview":
        return lab.preview(track, body["move"])
    if path == "save":
        return save(lab, track, body["name"])
    if path == "alternative":
        return lab.alternative(track, body["at"])
    if path == "station":
        other = lab.evaluate(body["compare"])
        require(other["receipt"] == body["reference"], "对照分支已经变化，不能叠加。", 409)
        at, machine = body["at"], body["machine"]
        check_at(lab.s, track, at, other)
        horizon = max(track["end"], other["end"])
        return dict(
            current=simulation.occupation(track, machine, at, horizon),
            other=simulation.occupation(other, machine, at, horizon),
            receipt=track["receipt"],
            reference=other["receipt"],
        )
    if path == "review":
        return dict(
            title="时序 · 独立仿真记录，未下发",
            checked_at=now(),
            context=lab.context(),
            baseline=lab.s["before"],
            execution=track,
            verification="recomputed",
        )
    from . import coach

    return coach.ask(lab, track, body["query"], cancel=cancel)
