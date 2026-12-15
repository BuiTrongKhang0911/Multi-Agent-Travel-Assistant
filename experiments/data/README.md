# Frozen benchmark data

This snapshot captures the input data verified on 2026-12-15. The three Extended JSON Lines files matched the live MongoDB collections document by document, including BSON types. Their normalized SHA-256 hashes also matched all three E2E manifests. The OSRM matrix and boundaries were first hashed for this snapshot. The older E2E manifests do not independently attest their historical versions.

| File | Contents |
| --- | --- |
| pois.mongo.jsonl | 884 POIs with their original MongoDB IDs |
| labels.mongo.jsonl | 151 base and runtime label definitions |
| tags.mongo.jsonl | 10,458 assignments including room references |
| travel_matrix.json | OSRM driving durations in seconds and distances in metres for 786 POIs and 617,010 directed pairs |
| hcm_administrative_boundaries.jsonl | Metadata and 191 geometries covering one city, 22 districts and 168 wards |

## Reproduce the inputs

Run from the repository root. The first command checks the archive alone. The second also checks the active input files, tolerating CRLF differences in the backend checkout.

~~~powershell
python -B experiments/data/verify.py
python -B experiments/data/verify.py --check-backend
~~~

The E2E and Planning baseline runners verify all five SHA-256 hashes here before loading data. They use the frozen POIs, labels, assignments, travel matrix and boundaries. References to backend data in historical suite manifests are mapped to the corresponding snapshot files. The optional backend check only compares the two copies.

Run each benchmark with a fresh cache and output directory. E2E initializes an isolated MongoDB database and rebuilds its Typesense index. The Planning baselines read the local files directly. No production database restore is needed. Queries, gold and saved outputs remain in their respective experiment directories. Identical data does not guarantee identical model responses or solver choices.
