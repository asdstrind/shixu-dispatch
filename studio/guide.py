"""Replay the three S2 operator questions offline against the same verified course snapshots."""

from . import coach, lab
from .base import ROOT, parse, require, sha

ARCHIVE = ROOT / "acceptance" / "v5" / "walkthrough.json"
QUESTION_DIGEST = "ddfdcd44891d38491755243864a2d5bc37970e4643f5d3768973711170ff87d1"
DECISION_DIGEST = "842fb456897ba5cb2e53475098c4c2c869d101c40c357f46ba40bd1b0a6b7af8"


def replay(jobs):
    """Verify the plans against their original hashes without publishing trace files."""
    prompts = parse(ARCHIVE.read_bytes())
    require(
        sha(prompts) == QUESTION_DIGEST and sha(prompts["verified"]) == DECISION_DIGEST
        and len(prompts["turns"]) == 3,
        "S2 演示数据校验失败。",
    )
    session = lab.Lab(jobs, "S2")
    solutions = session.replan(dict(allow=True, blocked={}, recoveries={}))
    tracks = solutions["tracks"]
    decision = prompts
    require(set(tracks) == set(prompts["verified"]), "S2 候选覆盖不完整。")
    for method, t in tracks.items():
        require(
            sha([t["plan"], t["metrics"]]) == prompts["verified"][method],
            "S2 复算与实测排程不一致。",
        )
    require(solutions["decision"]["strategy"] == decision["recommended"], "S2 复算策略不一致。")
    steps = []
    order = (("disrupted", "substitute"), ("substitute", "disrupted"), ("example", "substitute"))
    tracks["disrupted"] = session.evaluate(dict(seed="disrupted", moves=[]))
    for turn, (current, reference) in zip(prompts["turns"], order, strict=True):
        track = session.evaluate(turn["recipe"])
        if current == "example":
            tracks[current] = track
        question = dict(
            text=turn["text"], focus=turn["task"], at=turn["at"], mode="offline", compare=turn["compare"]
        )
        answer = coach.ask(session, track, question)
        require(
            turn["model"]["mode"] == "live"
            and turn["model"]["usage"]["total_tokens"] > 0
            and answer["model"]["requests"] == 0
            and track["receipt"] == tracks[current]["receipt"] == turn["receipt"]
            and tracks[reference]["receipt"] == answer["reference"]
            and answer["action"] == turn["checked"]
            and answer["lines"] == turn["answer"]
            and sha(track["orders"]) == turn["order_sha256"],
            "沙盘实测追问复算失败，已停止载入。",
        )
        # The recorded model's rule search is not a new local keyword search.
        answer["evidence"] = jobs.library.get(turn["rules"])
        answer["model"] = dict(
            turn["model"], mode="replay", recorded_requests=turn["model"]["requests"], requests=0
        )
        steps.append(
            dict(text=turn["text"], focus=turn["task"], answer=answer, current=current, reference=reference)
        )
    del tracks["disrupted"]
    return dict(
        key=session.key,
        source="S2-" + DECISION_DIGEST[:9],
        digest=DECISION_DIGEST,
        questions=QUESTION_DIGEST,
        recommended=decision["recommended"],
        tracks=tracks,
        steps=steps,
    )
