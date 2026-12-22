# Semantic Validation and Record Isolation (`05.08`)

`tools/validate_and_isolate.py` validates every card rule, tax rule, and collector feed across 9 axes and isolates failing entries into `state/quarantine.json` and `dist/v1/incidents.json` without blocking independent valid changes.

## 9 Validation Axes

1. **Identity:** unique `rule_id`/`issuer_id`/`tax_rule_id`/`feed_id` and FK membership.
2. **Direction:** `base_currency != quote_currency` plus directional FX bounds (blocks inverted pairs).
3. **Currency:** ISO 4217 validity and shard match.
4. **Product:** non-empty `product_name` and `product_id` scoped under `issuer_id`.
5. **Operation:** strictly `credit_spot_purchase`.
6. **Units:** ASCII decimal strings (`^[0-9]+(\.[0-9]+)?$`), percentages in `[0, 100]`, FX rates `> 0`.
7. **Cost composition:** forbids double-counting (`embedded` must have `markup_pct: null`, `zero` must be `"0.00"`, no duplicate `tax_rule_ids`, `benefit.target_tax_rule_id` must be present).
8. **Validity window:** `valid_from <= valid_until`, non-overlapping `scheduled_revisions[]`, revocation detection.
9. **Source coherence:** valid `source_ids`, cross-checked against `state/collector_status.json` and 7-day rolling `state/collector_events.jsonl`.

## 4 Failure Classes and Error-Dialog Escalation

| Class | Code | Short Name | Preserve Prior Data | Retry Next Run | User Error Dialog / Feedback |
|---|---|---|---|---|---|
| `read_failure` (`<= 48h`) | `null` | — | Yes (if admissible) | Yes | No |
| `read_failure` (`> 48h` in logs) | `CC-DATA-009` | `SOURCE_READ_STALLED` | Yes (if admissible) | Yes | **Yes** (`feedback_eligible: true`, `prompt_error_dialog: true`) |
| `contradiction` | `CC-DATA-011` | `SOURCE_DATA_CONFLICT` | No | No (until fixed) | No |
| `unconfirmed` | `CC-DATA-012` | `SOURCE_UNCONFIRMED` | Yes (within tolerance) | Yes | No |
| `confirmed_revocation` | `CC-DATA-010` | `SOURCE_RULE_REVOKED` | **No** (stop immediately) | No | **Yes** (`feedback_eligible: true`, `prompt_error_dialog: true`) |

Duration for `read_failure` is computed by comparing timestamps in `state/collector_events.jsonl` and `state/collector_status.json` (`max(log_duration_hours, status_duration_hours)`).

## Validity and Revocations (`05.13`)

- `db/revocations.json` lists confirmed revocations: `target_type` (`card_rule` or `tax_rule`), `target_id`, `revoked_from` and `source_ids`. It is published as `revocations.json`.
- The register is separate from the rules, so an old copy of a rule cannot hide a revocation. `tools/build_catalog.py` refuses to remove or change a published entry. Clients keep the union of every entry they have received.
- Only a revision with `valid_from` on or after `revoked_from` can be used again.
- `valid_until` is the last day in force. `unconfirmed_since` is the first day on which the source of a card rule could not be confirmed again. It is entered by hand: a failed download alone does not set it.
- Both start the commercial tolerance in the client, three business days by default. It does not cover revocations or taxes.
- Dates are local to the market of the rule (`timezone` in `markets.json`). The calculation is in the Rust core (`terms.rs`). No date comes from the time of a build, download or restore.
