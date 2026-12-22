"""List the official pages whose percentages changed since a person last reviewed them.

Exits with 1 while there is something to review, so that the scheduled workflow fails and GitHub notifies the owner.
If a percentage changed, record it with tools/history.py. After that, or without a change: python3 tools/review_changes.py --done <feed_id> [...]
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def pending(root: Path) -> list[dict]:
    def load(path: Path):
        return json.loads(path.read_text(encoding="utf-8"))

    feeds = load(root / "state/collector_status.json")["feeds"]
    config = {f["feed_id"]: f for f in load(root / "db/collectors.json")["feeds"]}
    sources = {f"watch.{s['source_id']}": s for s in load(root / "db/sources.json")}
    rules = [r for path in sorted((root / "db/cards").glob("*.json")) for r in load(path)["rules"]]
    found = []
    for feed_id, entry in sorted(feeds.items()):
        if "changed_at" not in entry:
            continue
        now, before = set(entry["content_facts"]), set(entry["reviewed_facts"])
        feed, source_id = config.get(feed_id, {}), feed_id.removeprefix("watch.")
        found.append({
            "feed_id": feed_id,
            "url": feed.get("url") or sources.get(feed_id, {}).get("url"),
            "changed_at": entry["changed_at"],
            "removed": sorted(before - now),
            "added": sorted(now - before),
            "tax_rule_id": feed.get("tax_rule_id"),
            "rules": {r["rule_id"]: r["fx_model"]["markup_pct"] for r in rules
                      if source_id in r["source_ids"] or feed.get("issuer_id") == r["issuer_id"]},
        })
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--done", nargs="+", metavar="FEED_ID", default=[])
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    items = pending(args.root)
    if args.done:
        if unknown := set(args.done) - {i["feed_id"] for i in items}:
            parser.error(f"not pending: {', '.join(sorted(unknown))}")
        path = args.root / "state/collector_status.json"
        state = json.loads(path.read_text(encoding="utf-8"))
        for feed_id in args.done:
            entry = state["feeds"][feed_id]
            entry["reviewed_facts"] = entry["content_facts"]
            del entry["changed_at"]
        path.write_text(json.dumps(state, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        items = [i for i in items if i["feed_id"] not in args.done]
    print(f"PAGES TO REVIEW: {len(items)}")
    for i in items:
        print(f"- {i['feed_id']} (since {i['changed_at']}): {i['url']}")
        print(f"  removed: {', '.join(i['removed']) or '-'} | added: {', '.join(i['added']) or '-'}")
        if i["tax_rule_id"]:
            print(f"  tax: {i['tax_rule_id']}")
        for rule_id, markup in i["rules"].items():
            print(f"  rule: {rule_id} (markup {markup if markup is not None else 'unknown'})")
    return 1 if items else 0


if __name__ == "__main__":
    raise SystemExit(main())
