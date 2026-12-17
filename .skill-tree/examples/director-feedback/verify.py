"""Offline consistency checks for the study. Reads only the synthetic and aggregate data file."""
from itertools import product
import json
from pathlib import Path


def check(condition, message):
    if not condition:
        raise ValueError(message)


def score_cases(rows):
    results = {}
    seen = set()
    for name, scenario, raw, failed, cues, target, reason in rows:
        check(name not in seen and scenario and reason, name)
        seen.add(name)
        check(type(target) is bool and type(raw) is int and type(failed) is int
              and 0 <= failed <= raw, name)
        flags = set(cues.split())
        check(flags <= {"linked", "heat", "objection", "recurrence", "harm", "progress", "stop"}, name)
        eligible = "linked" in flags and "stop" not in flags
        objection = "objection" in flags
        contradiction = bool(flags & {"recurrence", "harm"})
        repeat = failed >= 2 and "progress" not in flags
        candidates = {"heated surface": "heat" in flags, "raw >= 3": raw >= 3,
                      "objection": eligible and objection,
                      "contradiction or harm": eligible and contradiction,
                      "flat repeat >= 2": eligible and repeat,
                      "objection AND repeat": eligible and objection and repeat}
        for threshold in (1, 2, 3, 5):
            candidates[f"union at {threshold}"] = eligible and (
                objection or contradiction or (failed >= threshold and "progress" not in flags))
        for policy, predicted in candidates.items():
            bucket = results.setdefault(policy, {"TP": [], "FP": [], "FN": [], "TN": []})
            bucket[("T" if predicted == target else "F") + ("P" if predicted else "N")].append(name)
    for policy, buckets in results.items():
        tp, fp, fn, tn = map(len, buckets.values())
        print(f"{policy:24} {tp:2} {fp:2} {fn:2} {tn:2}    P={tp/(tp+fp):.3f} R={tp/(tp+fn):.3f}")
    baseline = results["union at 2"]
    for key in ("FP", "FN"):
        print(key, *baseline[key])
    check(len(seen) == 40 and baseline["FP"] == ["strong-taste", "implicit-trials"]
          and baseline["FN"] == ["quiet-defect", "silent", "progress-mask", "one-miss-risk"], "Replay changed")
    check("quote" in results["heated surface"]["FP"] and "burst" in results["raw >= 3"]["FP"]
          and "claimed-fix" in results["raw >= 3"]["FN"], "Missing counterexamples")


def check_aggregates(a):
    # Marginal consistency only. The original, private selection is not part of this fixture.
    counts = a["counts"]
    check(sum(counts) == a["feedback"] and len(counts) <= a["journals"]
          and a["with_task"] <= a["feedback"] <= a["owner"] <= a["events"], "Totals")
    previous = a["feedback"]
    for index, (threshold, runs, rows, links, direct) in enumerate(a["thresholds"], 1):
        check(threshold == index and runs == sum(n >= threshold for n in counts)
              and rows == sum(max(n - threshold + 1, 0) for n in counts)
              and 0 <= direct <= links <= min(previous, rows), "Threshold margins")
        previous = links
    capture = a["capture"]
    created, reused = (sum(pair) for pair in zip(capture["confirmed"], capture["unconfirmed"]))
    check(created + reused == 180 and created == 129
          and created == capture["fingerprints"] + capture["groups_with_successor"], "Receipt margins")


def check_gates():
    # Finite abstraction. A bit represents verified evidence, never merely an input claim.
    names = ("candidate", "current_scope", "audit", "fresh", "allowed_origin", "continue",
             "correctable", "independent_proof", "right_queue", "intake", "minimal_report")
    reads = writes = 0
    witnesses = set()
    for bits in product((False, True), repeat=len(names)):
        (cue, scoped, audit, fresh, origin, proceed, fault, proof, queue, intake, safe) = bits
        investigate = cue and scoped and audit and fresh and origin and proceed
        offer = investigate and fault and proof and queue and intake and safe
        reads += investigate
        writes += offer
        check(not offer or (investigate and all(bits)), "Unauthorized proposal")
        if sum(bits) == len(bits) - 1:
            missing = bits.index(False)
            # Negative control: omitting the only false guard must admit a forbidden path.
            if all(bits[:missing] + bits[missing+1:]) and not offer:
                witnesses.add(names[missing])
    check(witnesses == set(names) and (reads, writes) == (32, 1), "Guard coverage")
    print("gate valuations", 2**len(names), "investigate", reads, "offer", writes,
          "single-guard witnesses", len(witnesses))


def check_replays():
    # One verified queue and fingerprint. Each transition is one serialized transaction.
    # A and B are distinct occurrences. X reuses A with another body.
    initial = (0, 0, ())  # last allocated number, live number, immutable receipt entries
    states = {initial}
    edges = replays = conflicts = 0
    for _ in range(6):
        successors = set()
        for last, live, receipts in states:
            for event in ("A", "B", "X", "close", "lost-ack"):
                edges += 1
                prior = dict(receipts)
                current = prior.copy()
                count, active = last, live
                if event == "close":
                    active = 0
                elif event != "lost-ack":
                    key = "B" if event == "B" else "A"
                    if key in prior:
                        if prior[key][0] == event:
                            replays += 1
                        else:
                            conflicts += 1
                    else:
                        if not active:
                            count += 1
                            active = count
                        current[key] = (event, active)
                after = (count, active, tuple(sorted(current.items())))
                check(prior.items() <= current.items(), "Original receipt changed")
                check({value[1] for value in current.values()} == set(range(1, count + 1)),
                      "Orphan or duplicate allocation")
                if event != "close" and len(current) == len(prior):
                    check(after == (last, live, receipts), "Replay, conflict or lost ack mutated state")
                if live and len(current) > len(prior):
                    check(active == live and last == count and current[key][1] == live,
                          "Duplicate live successor")
                if not live and len(current) > len(prior):
                    check(active == count == last + 1 and current[key][1] == active, "Missing successor")
                successors.add(after)
        states = successors
    check(replays and conflicts and any(count == 2 for count, _, _ in states), "Coverage")
    print("replay model: depth 6, unique final states", len(states), "state/action checks", edges)

def check_races():
    # Both occurrences have one fingerprint. Each writer reads then commits once.
    from itertools import combinations
    duplicates = [0, 0]
    for slots in combinations(range(4), 2):
        schedule = [int(i in slots) for i in range(4)]
        for recheck in (False, True):
            snapshots, allocated = {}, []
            for writer in schedule:
                if writer not in snapshots:
                    snapshots[writer] = bool(allocated)
                elif not snapshots[writer] and not (recheck and allocated):
                    allocated.append(writer)
            duplicates[recheck] += len(allocated) > 1
    check(duplicates == [4, 0], "Read/commit interleavings")
    print("duplicate allocations out of 6 schedules: stale read 4, serialized recheck 0")


if __name__ == "__main__":
    data = json.loads(Path(__file__).with_name("cases.json").read_text(encoding="utf-8"))
    check_aggregates(data["historical_aggregates"])
    score_cases(data["cases"])
    check_gates()
    check_replays()
    check_races()
