#!/usr/bin/env python3
"""Archive the terms of a card rule or tax before they change.

    python3 tools/history.py br.nubank.gold.mastercard --from 2027-03-01 --percent 4.5
    python3 tools/history.py <id> --from 2027-03-01             # then edit the new terms in db/ by hand
    python3 tools/history.py <id> --correction --percent 4.5    # the published percentage was wrong and was never in force

With --detected, --from is the day on which the change was seen, because the issuer gave no start date.
"""
import argparse
import datetime as dt
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# What decides the cost of a purchase, and what is archived with it.
COSTS = {"rule_id": ("fx_model", "benefit"), "tax_rule_id": ("rate_pct", "tax_base")}
KEPT = ("revision", "valid_from", "valid_until", "scheduled_revisions", "verified_at", "confirmed_since", "source_ids")


def costs_of(rule: dict) -> tuple[str, ...]:
    return COSTS["rule_id" if "rule_id" in rule else "tax_rule_id"]


def history_issue(rule: dict) -> str | None:
    """Why the history of this rule cannot be used."""
    history = rule.get("history") or []
    last, revisions = "", [entry.get("revision") for entry in history] + [rule.get("revision")]
    try:
        if any(a >= b for a, b in zip(revisions, revisions[1:])):
            return "history_revisions_out_of_order"
        for entry in history:
            if any(key not in entry for key in costs_of(rule)):
                return "history_without_costs"
            start, end = entry.get("valid_from") or "", entry["replaced_on"]
            dt.date.fromisoformat(end)
            if start >= end or last and start != last:
                return "history_dates_out_of_order"
            if entry.get("last_seen") and not start <= entry["last_seen"] < end:
                return "history_last_seen_out_of_order"
            last = end
    except (KeyError, TypeError, ValueError):
        return "invalid_history"
    if (rule.get("confirmed_since") or "") > (rule.get("verified_at") or "9999"):
        return "confirmed_after_verified"
    if history and rule.get("valid_from") != last:
        return "history_not_followed_by_the_current_terms"
    return None


def lost_history(previous: list[dict], current: list[dict], today: str) -> list[str]:
    """Rules whose published terms were changed without being archived."""
    def key(rule: dict) -> str:
        return rule.get("rule_id") or rule["tax_rule_id"]

    def started(rule: dict) -> list:
        return [s for s in rule.get("scheduled_revisions") or [] if s["valid_from"] <= today]

    now, lost = {key(r): r for r in current}, []
    for old in previous:
        new = now.get(key(old))
        if new is None:
            continue
        kept = {entry["revision"] for entry in new.get("history") or []}
        changed = any(old.get(k) != new.get(k) for k in costs_of(old)) or any(s not in started(new) for s in started(old))
        archived = old["revision"] in kept or (
            new.get("corrects_revision") == old["revision"] and new["revision"] > old["revision"])
        if not {entry["revision"] for entry in old.get("history") or []} <= kept or changed and not archived:
            lost.append(key(old))
    return lost


def change(rule: dict, start: str | None, percent: str | None, detected: bool, correction: bool, today: str) -> None:
    if correction:
        rule["corrects_revision"] = rule["revision"]
    else:
        if not start or not (rule.get("valid_from") or "") < start <= today:
            raise SystemExit("--from must be after the start of the current terms and not in the future. "
                             "A future change goes in scheduled_revisions.")
        entry = {k: rule[k] for k in (*costs_of(rule), *KEPT) if k in rule} | {"replaced_on": start}
        rule["history"] = [*(rule.get("history") or []), entry | ({"end_detected": True} if detected else {})]
        rule |= {"valid_from": start, "valid_until": None, "scheduled_revisions": []}
        rule.pop("corrects_revision", None)
        rule.pop("confirmed_since", None)
    rule.pop("unconfirmed_since", None)
    rule["revision"] += 1
    if "fx_model" in rule:
        rule["verified_at"] = today
        if percent is not None:
            zero = not float(percent)
            rule["fx_model"] = rule["fx_model"] | {
                "markup_mode": "zero" if zero else "added", "markup_pct": "0.00" if zero else percent}
    elif percent is not None:
        rule["rate_pct"] = percent
    if issue := history_issue(rule):
        raise SystemExit(issue)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("id")
    parser.add_argument("--from", dest="start", type=lambda d: dt.date.fromisoformat(d).isoformat())
    parser.add_argument("--percent", type=lambda p: p if p.replace(".", "", 1).isdecimal() else parser.error("invalid percent"))
    parser.add_argument("--detected", action="store_true")
    parser.add_argument("--correction", action="store_true")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    if args.correction and (args.start or args.detected):
        parser.error("--correction keeps the dates")
    for path in (args.root / "db/taxes.json", *sorted((args.root / "db/cards").glob("*.json"))):
        data = json.loads(path.read_text(encoding="utf-8"))
        for rule in data if isinstance(data, list) else data["rules"]:
            if args.id in (rule.get("rule_id"), rule.get("tax_rule_id")):
                if args.detected and "tax_rule_id" in rule:
                    parser.error("a tax follows the start date of its law")
                change(rule, args.start, args.percent, args.detected, args.correction, dt.date.today().isoformat())
                path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
                print(f"{args.id}: revision {rule['revision']} in {path.relative_to(args.root)}")
                return
    parser.error(f"unknown id: {args.id}")


if __name__ == "__main__":
    main()
