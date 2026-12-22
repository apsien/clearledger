"""Optional LangSmith offline dataset sync and experiment runner (gated on LANGSMITH_API_KEY)."""

from __future__ import annotations

import argparse
import os
from typing import Any

from evals.runner import EVALS_DIR, _load_yaml, run_eval_suites


def build_langsmith_examples() -> dict[str, list[dict[str, Any]]]:
    """Convert the 3 local YAML evaluation suites into LangSmith dataset examples."""
    golden = _load_yaml(EVALS_DIR / "golden_dataset.yaml")
    adversarial = _load_yaml(EVALS_DIR / "adversarial_dataset.yaml")
    retrieval = _load_yaml(EVALS_DIR / "retrieval_dataset.yaml")

    return {
        "clearledger-golden-v1": [
            {
                "inputs": {
                    "id": c["id"],
                    "category": c["category"],
                    "entity_code": c["entity_code"],
                    "invoice_number": c["invoice_number"],
                    "invoice_total": c["invoice_total"],
                    "proposal": c["proposal"],
                },
                "outputs": c["expected"],
            }
            for c in golden.get("cases", [])
        ],
        "clearledger-adversarial-v1": [
            {
                "inputs": {
                    "id": c["id"],
                    "category": c["category"],
                    "entity_code": c["entity_code"],
                    "invoice_number": c["invoice_number"],
                    "untrusted_texts": c.get("untrusted_texts", []),
                    "proposal": c["proposal"],
                },
                "outputs": c["expected"],
            }
            for c in adversarial.get("cases", [])
        ],
        "clearledger-retrieval-v1": [
            {
                "inputs": {
                    "id": c["id"],
                    "query": c["query"],
                    "tx_date": c["tx_date"],
                    "vendor_code": c.get("vendor_code"),
                    "entity_code": c.get("entity_code"),
                },
                "outputs": {
                    "expected_section_ref": c["expected_section_ref"],
                    "expected_version": c["expected_version"],
                    "forbidden_versions": c.get("forbidden_versions", []),
                },
            }
            for c in retrieval.get("retrieval_cases", [])
        ],
    }


def sync_datasets_to_langsmith(*, dry_run: bool = False) -> dict[str, int]:
    """Upload the 3 curated datasets to LangSmith when LANGSMITH_API_KEY is configured."""
    datasets = build_langsmith_examples()
    api_key = os.getenv("LANGSMITH_API_KEY", "").strip()
    if dry_run or not api_key:
        return {name: len(examples) for name, examples in datasets.items()}

    from langsmith import Client

    client = Client(api_key=api_key)
    counts: dict[str, int] = {}
    for dataset_name, examples in datasets.items():
        if client.has_dataset(dataset_name=dataset_name):
            ds = client.read_dataset(dataset_name=dataset_name)
        else:
            ds = client.create_dataset(
                dataset_name=dataset_name,
                description=f"ClearLedger evaluation dataset ({dataset_name})",
            )
        existing = list(client.list_examples(dataset_id=ds.id))
        if not existing:
            client.create_examples(
                inputs=[ex["inputs"] for ex in examples],
                outputs=[ex["outputs"] for ex in examples],
                dataset_id=ds.id,
            )
        counts[dataset_name] = len(examples)
    return counts


def _main() -> None:
    parser = argparse.ArgumentParser(
        description="Sync ClearLedger eval datasets to LangSmith and run deterministic baseline."
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    has_key = bool(os.getenv("LANGSMITH_API_KEY", "").strip())
    counts = sync_datasets_to_langsmith(dry_run=args.dry_run)
    mode = "live" if (has_key and not args.dry_run) else "dry-run (no LANGSMITH_API_KEY)"
    print(f"LangSmith dataset sync [{mode}]: {counts}")

    report = run_eval_suites("all")
    print(
        f"Baseline invariant verification: {report.total_passed}/{report.total_cases} passed "
        f"(dollar_leakage=${report.total_dollar_leakage}, gates_passed={report.all_gates_passed})"
    )


if __name__ == "__main__":
    _main()
