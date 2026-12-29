# ReproJourney demo setup for a new team member

The demo seed manages only the synthetic demo user `00000000-0000-0000-0000-000000000001` (`demo@reprojourney.local`). It adds the user's pregnancy, allergy, confirmed ultrasound, mild dizziness symptom, and initial risk row. **It never inserts, deletes, or changes rows in `knowledge_chunks`.** The cleanup script also leaves `knowledge_chunks` untouched.

The handoff order is:

1. Create an empty target database with the current schema.
2. Export the already-ingested `knowledge_chunks` table from the source database and restore it into the target database. This transfers chunk text and existing 768-dimensional vectors; no re-chunking or embedding is needed.
3. Run the demo seed for the synthetic user.
4. Start the app and follow the demo flow below.

## 1. Create the target schema

Create the PostgreSQL database itself first (for example, in pgAdmin). `db/migrations/schema.sql` does not issue `CREATE DATABASE`; it creates the required extensions, all project tables, indexes, and triggers inside the database you selected. Run the whole file once against an empty database using pgAdmin Query Tool or `psql`. It is not a rerunnable migration for an already initialized database because its table and index statements do not use `IF NOT EXISTS` throughout. The schema's `knowledge_chunks` definition matches the existing export: `chunk_id VARCHAR(255)`, `section VARCHAR(255)`, and `embedding VECTOR(768)`. Its HNSW, full-text, and metadata indexes are created as part of the same schema script. The transfer utility checks the target vector type before importing.

## 2. Export and transfer the ingested knowledge table

Run on the source project/database, where `.env` points to the database that already contains the real knowledge chunks. This uses the project's Python PostgreSQL driver, so `pg_dump` and `pg_restore` are not required. Share the generated archive through the team's approved file store; it can contain licensed or sensitive knowledge text, so don't commit it to Git.

```powershell
python db/seeds/knowledge_chunks_transfer.py export --file backups/knowledge_chunks.csv.gz
```

On the new member's machine, first apply the schema in step 1 and set `.env` to their target database. The provided `knowledge/backups/knowledge_chunks.csv.gz` is detected automatically, so import can be run directly from the project root with no `--file` argument. The importer also accepts the plain `.csv` export; if using a different location, pass `--file PATH`. Import it before or after running the demo seed (the seed leaves this table untouched):

```powershell
python db/seeds/knowledge_chunks_transfer.py import
```

The target `knowledge_chunks` table must be empty before import. The script streams the stored columns and vectors as-is, accepts the CSV's column order (including the pgAdmin export order), verifies the archive columns and target embedding type, and does not re-chunk or re-embed content. It refuses to overwrite an existing archive or import over existing target rows.

## 3. Add demo user data

```powershell
python db/seeds/run_demo_seed.py seed
python db/seeds/run_demo_seed.py verify
```

`seed` asks for confirmation because it resets the fixed demo user's own rows. It preserves the restored knowledge table. `verify` is read-only. `python db/seeds/run_demo_seed.py clean` removes only demo-user PostgreSQL data; it preserves the knowledge table and Agent 5's append-only JSONL file.

## 4. Run the project demo

```powershell
uvicorn main:app --reload --port 8000
```

Open the patient address `http://localhost:8000/` (create a profile, log in, or use a sample profile). The old developer page with a prefilled demo user is only at `/debug` when `DEBUG_ROUTES=1`.

1. Send the Agent 1 example to route through Agents 2 and 3. Review any Agent 2 pending proposal before confirming or rejecting it.
2. Select Agent 4 and run the seeded state assessment. The synthetic dizziness symptom is intended to exercise the moderate-risk rule.
3. Select Agent 5 and run the prefilled `agent=risk` audit query. Run Agent 4 first so there is a recent risk event to find.

To inspect the restored vector dimensions:

```sql
SELECT vector_dims(embedding) AS dimensions, COUNT(*) AS chunks
FROM knowledge_chunks
GROUP BY vector_dims(embedding)
ORDER BY dimensions;
```
