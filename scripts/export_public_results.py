"""Export aggregate evidence without private traces or machine-specific source paths."""

import argparse
import csv
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path("docs/evaluation/data"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    def read(name):
        return json.loads((args.source / name).read_text(encoding="utf-8"))

    def write(name, value):
        (args.out / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    with (args.source / "all48-case-metrics.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = [field for field in reader.fieldnames if field != "source_directory"]
        rows = [{field: row[field] for field in fields} for row in reader]
    assert len(rows) == 240
    with (args.out / "case-metrics.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    aggregate = read("aggregate.json")
    write("aggregate.json", {key: aggregate[key] for key in (
        "complete", "updated_at_utc", "expected_results", "scored_results", "historical_controls_reused",
        "groups", "domains", "paired_ablations", "actual_api_usage", "pricing", "sensitivity_without_recovered_case")})
    audit = read("audit.json")
    write("audit-summary.json", {key: audit[key] for key in (
        "passed", "fresh_grades", "protocols_matched_per_pair", "historical_ant_initial_protocols_matched",
        "same_candidate_images_per_case", "source_files_verified", "max_observed_upstream_concurrency",
        "provider_response_models", "process_metrics", "limitations")})
    for name in ("protocol.json", "protocol-amendments.json", "fmt-recovery.json"):
        write(name, read(name))
    revision = args.out / "source-revisions"
    revision.mkdir(exist_ok=True)
    name = "colony-before-tool-validation.py"
    (revision / name).write_bytes((args.source / "source-revisions" / name).read_bytes())
    write("publication.json", {
        "run": args.source.name, "measurements": 240,
        "omitted": ["machine-specific source_directory column", "raw model requests/responses", "environment databases",
                    "private benchmark reference data", "local process and cleanup details"],
        "original_final_artifacts_manifest": {
            key: read("final-artifacts-sha256.json")[key] for key in ("file_count", "total_bytes")},
    })
    print(f"Exported {len(rows)} measurement rows to {args.out}")


if __name__ == "__main__":
    main()
